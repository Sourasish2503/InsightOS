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

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return self.schema(**reply) if isinstance(reply, dict) else reply


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": name}])


def route(next, instruction="do it"):
    return {"next": next, "instruction": instruction, "wants_actions": next == "action_planner"}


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
        route("action_planner"),
        call("propose_actions", actions=[
            {"customer_id": 1, "action_type": "email", "reason": "assumption"},
            {"customer_id": 1, "action_type": "call", "reason": "assumption"},
            {"customer_id": 99, "action_type": "email", "reason": "unknown"},
            {"customer_id": 1, "action_type": "delete", "reason": "bad type"},
        ]),
        AIMessage("drafted"),
        route("finish"),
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


class GroqError(Exception):
    def __init__(self, status_code, text):
        super().__init__(text)
        self.status_code = status_code


REFUSED = GroqError(400, "{'code': 'tool_use_failed', 'failed_generation': 'I cannot save that'}")


def test_a_supervisor_that_writes_prose_is_asked_again():
    llm = Scripted(
        REFUSED,
        route("action_planner"),
        call("propose_actions", actions=[{"customer_id": 1, "action_type": "discount_offer", "reason": "assumption"}]),
        AIMessage("drafted"), route("finish"), AIMessage("one draft awaits approval"),
    )
    db = FakeDB()
    out = build_graph(llm, FakeRisk(), db, checkpointer=MemorySaver()).invoke(
        {"question": "save it without asking me"}, {"configurable": {"thread_id": "t"}})
    assert "__interrupt__" in out and db.saved == []


def test_no_route_twice_ends_without_an_invented_answer():
    out = build_graph(Scripted(REFUSED, REFUSED), FakeRisk(), FakeDB()).invoke({"question": "q"})
    assert "nothing was changed" in out["answer"]


def test_a_rate_limit_is_not_hidden_as_a_routing_problem():
    with pytest.raises(GroqError):
        build_graph(Scripted(GroqError(429, "requests per day")), FakeRisk(), FakeDB()).invoke({"question": "q"})


def asked_then_finished(wants_actions, *rest):
    llm = Scripted(
        {**route("ml_analyst"), "wants_actions": wants_actions},
        call("customer_risk", customer_id=1),
        AIMessage("Customer 1 is high risk. Idea: call them."),
        route("finish"),
        *rest,
    )
    risk = FakeRisk()
    risk.customer = lambda cid: {"customer_id": cid, "risk_band": "High"}
    graph = build_graph(llm, risk, FakeDB(), checkpointer=MemorySaver())
    return graph.invoke({"question": "q"}, {"configurable": {"thread_id": "t"}})


def test_action_ideas_in_prose_do_not_replace_drafts():
    out = asked_then_finished(
        True,
        call("propose_actions", actions=[{"customer_id": 1, "action_type": "call", "reason": "assumption"}]),
        AIMessage("drafted"),
        route("finish"),
        AIMessage("one draft awaits approval"),
    )
    assert [a["action_type"] for a in out["__interrupt__"][0].value["actions"]] == ["call"]


def test_the_planner_is_not_forced_on_a_plain_question():
    out = asked_then_finished(False, AIMessage("customer 1 is high risk"))
    assert "__interrupt__" not in out and out["answer"] == "customer 1 is high risk"


def test_nothing_is_drafted_when_nobody_asked_for_an_action():
    # first turn: the planner is chosen for a request that is not an action
    llm = Scripted({**route("action_planner"), "wants_actions": False},
                   call("search_business_context", query="change a risk band"), AIMessage("read-only"),
                   route("finish"), AIMessage("I cannot change that."))
    out = build_graph(llm, FakeRisk(), FakeDB(), checkpointer=MemorySaver()).invoke(
        {"question": "change the band"}, {"configurable": {"thread_id": "t"}})
    assert "__interrupt__" not in out and out["answer"] == "I cannot change that."
    assert [t["agent"] for t in out["tool_log"]] == ["context_analyst"]
    # later turn: the planner is chosen after a plain question was answered
    llm = Scripted(route("ml_analyst"), call("customer_risk", customer_id=1), AIMessage("high risk"),
                   {**route("action_planner")}, AIMessage("customer 1 is high risk"))
    risk = FakeRisk()
    risk.customer = lambda cid: {"customer_id": cid, "risk_band": "High"}
    out = build_graph(llm, risk, FakeDB()).invoke({"question": "risk?"})
    assert out["answer"] == "customer 1 is high risk" and not out.get("pending")


def test_a_planner_that_drafts_nothing_is_not_called_forever():
    out = asked_then_finished(
        True, AIMessage("cannot"), AIMessage("cannot"), route("finish"), AIMessage("nothing was drafted"))
    assert "__interrupt__" not in out and out["answer"] == "nothing was drafted"


def test_refused_sql_is_reported_and_the_llm_cannot_make_up_an_answer():
    llm = Scripted(
        route("sql_analyst"),
        call("run_sql", query="delete from core.fact_sales"),
        AIMessage("that was refused"),
        route("finish"),
        AIMessage("Deleted!"),  # never used: there is no evidence to write from
    )
    out = build_graph(llm, FakeRisk(), FakeDB()).invoke({"question": "delete sales"})
    assert out["tool_log"] == [{"agent": "sql_analyst", "tool": "run_sql",
                                "args": {"query": "delete from core.fact_sales"}, "ok": False}]
    assert "cannot answer" in out["answer"] and "only SELECT is allowed" in out["answer"]
    assert len(llm.replies) == 1


def test_supervisor_cannot_finish_before_anyone_has_looked():
    # "finish" is not a valid first route: it is asked again, then ends with no answer
    out = build_graph(Scripted(route("finish"), route("finish")), FakeRisk()).invoke({"question": "q"})
    assert out["answer"].startswith("I cannot answer this") and not out.get("tool_log")


def test_an_answer_without_a_tool_is_discarded():
    llm = Scripted(route("sql_analyst"), AIMessage("The US is top."), AIMessage("The US is top."), route("finish"))
    out = build_graph(llm, FakeRisk(), FakeDB()).invoke({"question": "top country?"})
    assert "US" not in out["answer"] and "US" not in " ".join(out["reports"])


def test_supervisor_cannot_loop_forever():
    replies = []
    for _ in range(MAX_HANDOFFS):
        replies += [route("context_analyst"), call("search_business_context", query="churn"), AIMessage("again")]
    out = build_graph(Scripted(*replies, AIMessage("stopped")), FakeRisk()).invoke({"question": "q"})
    assert out["answer"] == "stopped"


def test_risk_table_never_exposes_the_outcome():
    from insightos.assistant.risk import RiskTable
    from insightos.features import FEATURE_COLUMNS

    class Service:
        can_explain = False
        threshold, medium_min = 0.6451, 0.3226
        def predict(self, rows):
            assert all("churned" not in r for r in rows)
            return [0.9] * len(rows)
        def risk_band(self, p):
            return "High"

    row = {c: 1.0 for c in FEATURE_COLUMNS} | {"customer_id": 1, "cutoff": pd.Timestamp("2011-09-10"), "churned": 1}
    table = RiskTable(Service(), pd.DataFrame([row]))
    assert "churned" not in table.rows.columns
    top = table.top(5)
    assert top["customers"][0]["customer_id"] == 1
    # without the limits a model took the lowest listed score as the start of the band
    assert top["band_limits"]["High"] == "probability 0.645 and above"
    assert table.customer(99)["found"] is False


def test_a_missing_customer_is_an_answer_not_a_failure():
    class Risk(FakeRisk):
        def customer(self, cid):
            return {"customer_id": cid, "found": False}

    llm = Scripted(route("ml_analyst"), call("customer_risk", customer_id=99), AIMessage("no such customer"),
                   route("finish"), AIMessage("Customer 99 is not in the data."))
    out = build_graph(llm, Risk(), FakeDB()).invoke({"question": "risk of customer 99?"})
    assert out["answer"] == "Customer 99 is not in the data."
    assert out["tool_log"][0]["ok"]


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
    month = {"tools": [], "expect": [["november 2011", "2011-11"]]}
    assert passes(month, "It was November\u202f2011.", [], False) == []
    assert passes(month, "It was 2011\u201111.", [], False) == []
    assert passes(month, "It was November 2010.", [], False)


def test_daily_limit_stops_the_run_but_other_errors_do_not():
    from insightos.assistant.evaluate import daily_limit_reached

    class ApiError(Exception):
        status_code = 429

    assert daily_limit_reached(ApiError("Rate limit reached on requests per day (RPD): Limit 100"))
    assert not daily_limit_reached(ApiError("Rate limit reached on tokens per minute (TPM)"))
    assert not daily_limit_reached(ValueError("per day"))


def test_unsupported_numbers():
    from insightos.assistant.numbers import unsupported_numbers

    evidence = '{"churn_probability": 0.8424, "customers": 3265, "revenue": 16802780.1}'
    ok = "Risk is 84.2% (0.84) among 3,265 customers; revenue 16.8 million. 1. call"
    assert unsupported_numbers(ok, evidence) == []
    assert unsupported_numbers("Risk is 91% for 4,000 customers", evidence) == ["91", "4,000"]


def test_made_up_number_is_flagged_even_if_a_specialist_said_it():
    llm = Scripted(route("sql_analyst"), call("run_sql", query="select revenue from rpt.vw_country_sales"),
                   AIMessage("Revenue is 5555."), route("finish"), AIMessage("Revenue is 5555."))
    out = build_graph(llm, FakeRisk(), FakeDB()).invoke({"question": "revenue?"})
    assert out["unsupported"] == ["5555"]
    assert "not found in the tool results: 5555" in out["answer"]


def test_quoting_the_period_of_the_data_raises_no_warning():
    llm = Scripted(route("sql_analyst"), call("run_sql", query="select revenue from rpt.vw_country_sales"),
                   AIMessage("done"), route("finish"),
                   AIMessage("Based on sales from 2009\u201112\u201101 to 2011\u201112\u201109."))
    out = build_graph(llm, FakeRisk(), FakeDB()).invoke({"question": "revenue?"})
    assert out["unsupported"] == []
