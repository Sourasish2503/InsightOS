"""The agent graph.

    supervisor -> sql_analyst | ml_analyst | action_planner -> supervisor
    supervisor -> reviewer -> approval (pauses for a person) -> save

Only the save node writes, and it runs only after `interrupt` has returned a
person's decision. State is checkpointed, so a paused run can be resumed later.
"""
from __future__ import annotations

import json
import operator
from typing import Annotated, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from insightos.assistant.db import ACTION_TYPES
from insightos.assistant.numbers import unsupported_numbers
from insightos.assistant.retrieval import ContextStore

SPECIALISTS = ("sql_analyst", "ml_analyst", "action_planner")
MAX_HANDOFFS = 5
MAX_TOOL_ROUNDS = 4
MAX_ACTIONS = 10

PROMPTS = {
    "supervisor": (
        "You route work for a retail analytics assistant. Call `route` with one of: "
        "sql_analyst (sales, countries, products, months, segments), ml_analyst (churn "
        "scores, at-risk customers, why a customer is at risk), action_planner (draft "
        "retention actions; needs customer ids from ml_analyst first), or finish when the "
        "reports answer the question or nothing here can."
    ),
    "sql_analyst": (
        "You answer with SQL Server SELECT queries on the rpt views. Search the context "
        "for column names first. Report the numbers you got. If a query fails, fix it or "
        "say it failed."
    ),
    "ml_analyst": "You answer churn questions with the model tools. Scores are as of the latest cutoff date.",
    "action_planner": (
        "You draft retention actions for customers named in the earlier reports, using "
        "propose_actions. A person approves them later; you cannot save anything. Say the "
        "choice of action is an assumption."
    ),
    "reviewer": (
        "Write the final answer for a business user from the reports and tool results only. "
        "Never state a number that is not in them. Keep stated assumptions and the as-of date. "
        "If something could not be answered, say so plainly. Proposed actions are drafts "
        "awaiting approval."
    ),
}


class State(TypedDict, total=False):
    question: str
    next: str
    instruction: str
    handoffs: int
    reports: Annotated[list[str], operator.add]
    tool_log: Annotated[list[dict], operator.add]
    evidence: Annotated[list[str], operator.add]  # raw tool results only
    unsupported: list[str]
    pending: list[dict]
    answer: str
    saved: list[str]


def route(next: str, instruction: str = "") -> str:
    """Choose who works next: sql_analyst, ml_analyst, action_planner or finish."""
    return next


def _text(message) -> str:
    content = message.content
    if isinstance(content, list):
        return "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    return content or ""


def build_graph(llm, risk=None, db=None, context=None, checkpointer=None):
    context = context or ContextStore()
    cutoff = risk.cutoff if risk else None

    def search_business_context(query: str) -> str:
        """Search definitions, data limits, the retention playbook and SQL view columns."""
        return context.search(query)

    def run_sql(query: str) -> str:
        """Run one SELECT on the rpt reporting views (T-SQL)."""
        if db is None:
            return "ERROR: no database is configured (INSIGHTOS_SQL_CONN is not set)"
        return json.dumps(db.query(query))

    def top_risk_customers(limit: int = 10, sort_by: str = "probability") -> str:
        """Customers most likely to churn. sort_by: probability or revenue_at_risk."""
        if risk is None:
            return "ERROR: the churn model or snapshot data is not available"
        return json.dumps(risk.top(limit, sort_by))

    def customer_risk(customer_id: int) -> str:
        """One customer's churn probability, band and main drivers."""
        if risk is None:
            return "ERROR: the churn model or snapshot data is not available"
        return json.dumps(risk.customer(customer_id))

    def propose_actions(actions: list[dict]) -> str:
        """Draft actions. Each: {customer_id: int, action_type: call|email|discount_offer|win_back_campaign, reason: str}."""
        return "validated by the graph"

    tool = StructuredTool.from_function
    toolsets = {
        "sql_analyst": [tool(search_business_context), tool(run_sql)],
        "ml_analyst": [tool(search_business_context), tool(top_risk_customers), tool(customer_risk)],
        "action_planner": [tool(search_business_context), tool(customer_risk), tool(propose_actions)],
    }

    def validate(actions: list, already: list[dict]) -> tuple[list[dict], str]:
        good, bad = list(already), []
        for a in actions:
            try:
                item = {"customer_id": int(a["customer_id"]), "action_type": a["action_type"],
                        "reason": str(a["reason"]).strip()}
            except (KeyError, TypeError, ValueError):
                bad.append("an action needs customer_id, action_type and reason")
                continue
            if item["action_type"] not in ACTION_TYPES:
                bad.append(f"unknown action_type {item['action_type']}")
            elif risk is None or item["customer_id"] not in risk:
                bad.append(f"unknown customer {item['customer_id']}")
            elif len(good) >= MAX_ACTIONS:
                bad.append(f"limit of {MAX_ACTIONS} actions reached")
            elif not any((g["customer_id"], g["action_type"]) == (item["customer_id"], item["action_type"]) for g in good):
                good.append(item)
        note = f"{len(good)} drafted, awaiting human approval."
        return good, note + (" Rejected: " + "; ".join(bad) if bad else "")

    def briefing(state: State) -> str:
        parts = [f"Question: {state['question']}"]
        if cutoff:
            parts.append(f"Latest data cutoff: {cutoff}")
        parts += state.get("reports", [])
        if state.get("pending"):
            parts.append("Drafted actions: " + json.dumps(state["pending"]))
        return "\n\n".join(parts)

    def supervisor(state: State):
        done = state.get("handoffs", 0)
        if done >= MAX_HANDOFFS:
            return {"next": "finish"}
        reply = llm.bind_tools([tool(route)]).invoke(
            [SystemMessage(PROMPTS["supervisor"]), HumanMessage(briefing(state))]
        )
        args = reply.tool_calls[0]["args"] if reply.tool_calls else {}
        nxt = args.get("next")
        if nxt not in SPECIALISTS:
            nxt = "finish"
        return {"next": nxt, "instruction": args.get("instruction", ""), "handoffs": done + 1}

    def specialist(name: str):
        def node(state: State):
            tools = {t.name: t for t in toolsets[name]}
            model = llm.bind_tools(list(tools.values()))
            messages = [SystemMessage(PROMPTS[name]),
                        HumanMessage(briefing(state) + f"\n\nYour task: {state.get('instruction', '')}")]
            log, results, pending = [], [], state.get("pending", [])
            report = "stopped: too many tool calls"
            for _ in range(MAX_TOOL_ROUNDS):
                reply = model.invoke(messages)
                messages.append(reply)
                if not reply.tool_calls:
                    report = _text(reply)
                    break
                for call in reply.tool_calls:
                    ok = True
                    try:
                        if call["name"] not in tools:
                            raise ValueError(f"no tool called {call['name']}")
                        if call["name"] == "propose_actions":
                            pending, out = validate(call["args"].get("actions", []), pending)
                        else:
                            out = tools[call["name"]].invoke(call["args"])
                    except Exception as e:  # the model sees the reason and can retry
                        out = f"ERROR: {e}"
                    ok = not out.startswith("ERROR")
                    log.append({"agent": name, "tool": call["name"], "args": call["args"], "ok": ok})
                    results.append(f"{call['name']}: {out}")
                    messages.append(ToolMessage(out, tool_call_id=call["id"]))
            text = f"[{name}] {report}"
            if results:
                text += "\nTool results:\n" + "\n".join(results)
            return {"reports": [text], "tool_log": log, "evidence": results, "pending": pending}

        return node

    def reviewer(state: State):
        reply = llm.invoke([SystemMessage(PROMPTS["reviewer"]), HumanMessage(briefing(state))])
        answer = _text(reply)
        # specialists' prose does not count as evidence: a model may have made it up
        evidence = "\n".join([state["question"], cutoff or "", *state.get("evidence", []),
                              json.dumps(state.get("pending", []))])
        missing = unsupported_numbers(answer, evidence)
        if missing:
            answer += ("\n\nCheck before using: these numbers were not found in the tool "
                       "results: " + ", ".join(missing))
        return {"answer": answer, "unsupported": missing}

    def approval(state: State):
        # no side effects before interrupt: LangGraph re-runs this node on resume
        decision = interrupt({"actions": state["pending"], "as_of": cutoff})
        approve, who = [], ""
        if isinstance(decision, dict):
            who = str(decision.get("decided_by", "")).strip()
            approve = [i for i in decision.get("approve", [])
                       if type(i) is int and 0 <= i < len(state["pending"])]
        chosen = [state["pending"][i] for i in sorted(set(approve))]
        if not chosen or not who:
            return {"saved": ["nothing approved, nothing saved"], "pending": []}
        if db is None:
            return {"saved": ["not saved: no database is configured"], "pending": []}
        return {"saved": db.save_approved_actions(chosen, cutoff, who), "pending": []}

    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    for name in SPECIALISTS:
        g.add_node(name, specialist(name))
        g.add_edge(name, "supervisor")
    g.add_node("reviewer", reviewer)
    g.add_node("approval", approval)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: "reviewer" if s["next"] == "finish" else s["next"],
                            [*SPECIALISTS, "reviewer"])
    g.add_conditional_edges("reviewer", lambda s: "approval" if s.get("pending") else END, ["approval", END])
    g.add_edge("approval", END)
    return g.compile(checkpointer=checkpointer)
