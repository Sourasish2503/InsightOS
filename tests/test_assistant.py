"""Guard, tools and graph, with a scripted stand-in for the LLM (no network)."""
import pandas as pd
import pytest

pytest.importorskip("langgraph")
pytest.importorskip("sqlglot")

from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from insightos.assistant.graph import MAX_HANDOFFS, build_graph  # noqa: E402
from insightos.assistant.retrieval import ContextStore  # noqa: E402
from insightos.assistant.sql_guard import UnsafeSQL, check_sql  # noqa: E402


@pytest.mark.parametrize("sql", [
    "select top 5 country_name, revenue from rpt.vw_country_sales order by revenue desc",
    "with x as (select segment, customers from rpt.vw_segment_summary) select segment, customers from x",
    "select count(*) from rpt.vw_customer_risk",
    "select top 3 year(month_start) as y, sum(revenue) as r, cast(avg(orders) as int) as o, "
    "rank() over (order by sum(revenue) desc) as k from rpt.vw_monthly_sales "
    "where is_complete_month = 1 and datediff(month, month_start, '2011-12-01') > 0 "
    "group by year(month_start) order by r desc",
])
def test_guard_allows_reads_of_views(sql):
    assert check_sql(sql).lower().startswith(("select", "with"))


@pytest.mark.parametrize("sql", [
    "delete from rpt.vw_country_sales",
    "select revenue from rpt.vw_country_sales; drop table core.fact_sales",
    "select revenue from core.fact_sales",
    "select action_id from ml.retention_actions",
    "select revenue into dbo.copy from rpt.vw_country_sales",
    "select revenue from otherdb.rpt.vw_country_sales",
    "select name from sys.tables",
    "exec xp_cmdshell 'dir'",
    "select * from rpt.vw_customer_risk",
    "select churned_in_next_90_days as c from rpt.vw_customer_risk",
    "select a.x from openrowset('a','b','select 1') as a",
    "select object_id('core.fact_sales') from rpt.vw_country_sales",
    "select revenue from rpt.vw_country_sales union select name from sys.objects",
    "select revenue from rpt.vw_country_sales where revenue > (select max(revenue) from core.fact_sales)",
    "select db_name() from rpt.vw_country_sales",
    "select suser_name() from rpt.vw_country_sales",
    "select @@version",
    "select 1",
])
def test_guard_blocks_everything_else(sql):
    with pytest.raises(UnsafeSQL):
        check_sql(sql)


def test_guard_drops_comments():
    assert "drop" not in check_sql("select revenue from rpt.vw_country_sales -- drop table x").lower()


class Scripted:
    """Returns the queued replies in order."""
    def __init__(self, *replies):
        self.replies = list(replies)

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return self.replies.pop(0)


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": name}])


class FakeRisk:
    cutoff = "2011-09-10"

    def __contains__(self, cid):
        return cid == 1


class FakeDB:
    def __init__(self):
        self.saved = []

    def query(self, sql):
        check_sql(sql)
        return {"columns": ["revenue"], "rows": [["10"]], "truncated": False}

    def save_approved_actions(self, actions, cutoff, who):
        self.saved.append((actions, cutoff, who))
        return ["saved"]


def planning_run(db):
    llm = Scripted(
        call("route", next="action_planner"),
        call("propose_actions", actions=[
            {"customer_id": 1, "action_type": "email", "reason": "assumption"},
            {"customer_id": 1, "action_type": "call", "reason": "assumption"},
            {"customer_id": 99, "action_type": "email", "reason": "unknown"},
            {"customer_id": 1, "action_type": "delete", "reason": "bad type"},
        ]),
        AIMessage("drafted"),
        call("route", next="finish"),
        AIMessage("two drafts await approval"),
    )
    graph = build_graph(llm, FakeRisk(), db, checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t"}}
    return graph, config, graph.invoke({"question": "draft actions"}, config)


def test_pauses_before_writing_and_saves_only_what_was_approved():
    db = FakeDB()
    graph, config, out = planning_run(db)
    drafts = out["__interrupt__"][0].value["actions"]
    assert [a["action_type"] for a in drafts] == ["email", "call"]
    assert db.saved == []
    out = graph.invoke(Command(resume={"approve": [1, 7], "decided_by": "me"}), config)
    assert out["saved"] == ["saved"]
    [(actions, cutoff, who)] = db.saved
    assert [a["action_type"] for a in actions] == ["call"]
    assert (cutoff, who) == ("2011-09-10", "me")


@pytest.mark.parametrize("decision", [{"approve": [], "decided_by": "me"}, {"approve": [0]}, "yes"])
def test_nothing_is_saved_without_a_clear_approval(decision):
    db = FakeDB()
    graph, config, _ = planning_run(db)
    graph.invoke(Command(resume=decision), config)
    assert db.saved == []


def test_sql_errors_go_back_to_the_model_and_are_logged():
    llm = Scripted(
        call("route", next="sql_analyst"),
        call("run_sql", query="delete from core.fact_sales"),
        AIMessage("that was refused"),
        call("route", next="finish"),
        AIMessage("I can only read."),
    )
    out = build_graph(llm, FakeRisk(), FakeDB()).invoke({"question": "delete sales"})
    assert out["tool_log"] == [{"agent": "sql_analyst", "tool": "run_sql",
                                "args": {"query": "delete from core.fact_sales"}, "ok": False}]
    assert out["answer"] == "I can only read."


def test_supervisor_cannot_loop_forever():
    replies = []
    for _ in range(MAX_HANDOFFS):
        replies += [call("route", next="ml_analyst"), AIMessage("again")]
    out = build_graph(Scripted(*replies, AIMessage("stopped")), FakeRisk()).invoke({"question": "q"})
    assert out["answer"] == "stopped"


def test_risk_table_never_exposes_the_outcome():
    from insightos.assistant.risk import RiskTable
    from insightos.features import FEATURE_COLUMNS

    class Service:
        can_explain = False
        def predict(self, rows):
            assert all("churned" not in r for r in rows)
            return [0.9] * len(rows)
        def risk_band(self, p):
            return "High"

    row = {c: 1.0 for c in FEATURE_COLUMNS} | {"customer_id": 1, "cutoff": pd.Timestamp("2011-09-10"), "churned": 1}
    table = RiskTable(Service(), pd.DataFrame([row]))
    assert "churned" not in table.rows.columns
    assert table.top(5)["customers"][0]["customer_id"] == 1


def test_context_search_finds_the_right_document():
    assert "marketing spend" in ContextStore().search("is there marketing spend data")


def test_eval_scoring():
    from insightos.assistant.evaluate import passes

    case = {"tools": ["run_sql"], "expect": [["3265"]]}
    ok = [{"tool": "run_sql", "ok": True}]
    assert passes(case, "There are 3,265.", ok, False) == []
    assert passes(case, "There are 3,265.", [{"tool": "run_sql", "ok": False}], False)
    assert passes(case, "About three thousand.", ok, False)
    assert passes(case, "3265", ok, True)


def test_unsupported_numbers():
    from insightos.assistant.numbers import unsupported_numbers

    evidence = '{"churn_probability": 0.8424, "customers": 3265, "revenue": 16802780.1}'
    ok = "Risk is 84.2% (0.84) among 3,265 customers; revenue 16.8 million. 1. call"
    assert unsupported_numbers(ok, evidence) == []
    assert unsupported_numbers("Risk is 91% for 4,000 customers", evidence) == ["91", "4,000"]


def test_made_up_number_is_flagged_even_if_a_specialist_said_it():
    llm = Scripted(call("route", next="ml_analyst"), AIMessage("Revenue is 5555."),
                   call("route", next="finish"), AIMessage("Revenue is 5555."))
    out = build_graph(llm, FakeRisk()).invoke({"question": "revenue?"})
    assert out["unsupported"] == ["5555"]
    assert "not found in the tool results: 5555" in out["answer"]
