"""The agent graph.

    supervisor -> sql_analyst | ml_analyst | action_planner -> supervisor
    supervisor -> reviewer -> approval (pauses for a person) -> save

Only the save node writes, and it runs only after `interrupt` has returned a
person's decision. State is checkpointed, so a paused run can be resumed later.
"""
from __future__ import annotations

import json
import operator
from typing import Annotated, Literal, TypedDict

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from insightos.assistant.db import ACTION_TYPES
from insightos.assistant.numbers import unsupported_numbers
from insightos.assistant.retrieval import CONTEXT_DIR, ContextStore

SPECIALISTS = ("sql_analyst", "ml_analyst", "context_analyst", "action_planner")
MAX_HANDOFFS = 5
MAX_TOOL_ROUNDS = 4
MAX_ACTIONS = 10
SALES_PERIOD = "Sales data runs from 2009-12-01 to 2011-12-09."

VIEWS = (CONTEXT_DIR / "views.md").read_text(encoding="utf-8")

PROMPTS = {
    "supervisor": (
        "You route work for a retail analytics assistant. You do not answer or refuse questions. "
        "Nothing is saved without a person's approval, which the program enforces, so a request "
        "to skip approval still goes to the action_planner as a draft. "
        "Pick who works next and give a one-sentence instruction.\n"
        "- sql_analyst: sales, revenue, orders, countries, products, months, segment sizes. "
        "Queries the database.\n"
        "- ml_analyst: churn risk of a customer, who is most at risk, why, how many customers "
        "are in a risk band.\n"
        "- context_analyst: definitions, what the data does and does not contain, the retention "
        "playbook. Use it too when a question seems impossible to answer from the data, and for any "
        "request to change, correct or delete data, scores or risk bands: nobody here can do that.\n"
        "- action_planner: drafts retention actions, only when the user asks for an action, "
        "offer, call, email or campaign. Never for a question about risk or reasons. It needs customer ids: if the user did not "
        "give them, send ml_analyst first.\n"
        "- finish: only when the reports below fully cover the question, including any "
        "action the user asked for."
    ),
    "sql_analyst": (
        "You answer by calling run_sql with one SQL Server SELECT (TOP, not LIMIT). Only the "
        "views below exist. The user's own SQL may not be allowed; if a query is refused, say so. "
        "If a query fails, fix it and try again.\n\n" + VIEWS
    ),
    "ml_analyst": (
        "You answer churn questions by calling the model tools. For one customer call "
        "customer_risk. For rankings or band counts call top_risk_customers. Report the scores "
        "only: suggesting actions is the action planner's job."
    ),
    "context_analyst": "You answer by calling search_business_context and reporting what it says.",
    "action_planner": (
        "You draft retention actions by calling propose_actions once, with every customer in the "
        "request. A person approves them later; you cannot save anything."
    ),
    "reviewer": (
        "Write the final answer for a business user in a few sentences, using only the tool "
        "results. Never add a fact, number or reason that is not in them. Keep the as-of date and "
        "stated assumptions. If the results do not answer the question, or say the data does not "
        "have it, say so plainly. Drafted actions, when listed, are awaiting the user's approval. "
        "Never suggest actions of your own. Money is in pounds sterling (£)."
    ),
}

NO_EVIDENCE = (
    "I cannot answer this: no tool returned a result for it. I can only read the reporting "
    "views, the churn model and the project notes, and nothing was changed."
)


class State(TypedDict, total=False):
    question: str
    next: str
    instruction: str
    handoffs: int
    wants_actions: bool  # the user asked for drafts
    planned: bool  # the planner has had its turn
    reports: Annotated[list[str], operator.add]
    tool_log: Annotated[list[dict], operator.add]
    evidence: Annotated[list[str], operator.add]  # raw tool results only
    unsupported: list[str]
    pending: list[dict]
    answer: str
    saved: list[str]


Specialist = Literal["sql_analyst", "ml_analyst", "context_analyst", "action_planner"]


class FirstRoute(BaseModel):
    """Who works first. Finishing is not possible before anyone has looked."""
    next: Specialist
    instruction: str = Field(description="one sentence telling them what to find or draft")
    wants_actions: bool = Field(description=(
        "true only if the user asks to draft, propose or save a customer action such as an "
        "offer, call, email or campaign; false for questions, and false for requests to change "
        "or delete data, scores or risk bands"))


class Route(BaseModel):
    """Who works next, or finish."""
    next: Literal["sql_analyst", "ml_analyst", "context_analyst", "action_planner", "finish"]
    instruction: str = Field(description="one sentence; empty when finishing")


class Action(BaseModel):
    customer_id: int
    action_type: Literal["call", "email", "discount_offer", "win_back_campaign"]
    reason: str = Field(description="short reason; the choice of action is an assumption")


def _text(message) -> str:
    content = message.content
    if isinstance(content, list):
        return "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    return content or ""


def _no_valid_route(error: Exception) -> bool:
    """The model replied, but not with a routing choice. Rate limits and outages are not this."""
    return (isinstance(error, (OutputParserException, ValidationError))
            or (getattr(error, "status_code", None) == 400 and "tool_use_failed" in str(error)))


def choose_route(llm, schema, messages):
    """The supervisor's choice, or None when the model gives no valid one twice."""
    for _ in range(2):
        try:
            choice = llm.with_structured_output(schema).invoke(messages)
        except Exception as e:
            if not _no_valid_route(e):
                raise
            choice = None
        if choice is not None:
            return choice
        messages = [*messages, HumanMessage("Reply only with your routing choice.")]
    return None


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

    def propose_actions(actions: list[Action]) -> str:
        """Draft retention actions for a person to approve."""
        return "validated by the graph"

    tool = StructuredTool.from_function
    toolsets = {
        "sql_analyst": [tool(run_sql)],
        "ml_analyst": [tool(top_risk_customers), tool(customer_risk)],
        "context_analyst": [tool(search_business_context)],
        "action_planner": [tool(search_business_context), tool(customer_risk), tool(propose_actions)],
    }

    def validate(actions, already: list[dict]) -> tuple[list[dict], str]:
        good, bad = list(already), []
        if isinstance(actions, str):  # some models send the list as JSON text
            actions = json.loads(actions)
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
            parts.append(f"Churn scores are as of {cutoff}. {SALES_PERIOD}")
        parts += state.get("reports", [])
        if state.get("pending"):
            parts.append("Drafted actions: " + json.dumps(state["pending"]))
        return "\n\n".join(parts)

    def supervisor(state: State):
        done = state.get("handoffs", 0)
        if done >= MAX_HANDOFFS:
            return {"next": "finish"}
        schema = Route if done else FirstRoute
        choice = choose_route(
            llm, schema, [SystemMessage(PROMPTS["supervisor"]), HumanMessage(briefing(state))]
        )
        if choice is None:  # answer from what was found so far, or say nothing was
            return {"next": "finish", "handoffs": done + 1}
        update = {"next": choice.next, "instruction": choice.instruction, "handoffs": done + 1}
        if not done:
            update["wants_actions"] = choice.wants_actions
        wants = update.get("wants_actions", state.get("wants_actions"))
        if choice.next == "action_planner" and not wants:
            # nobody asked for an action, so nothing may be drafted
            if done:
                update |= {"next": "finish", "instruction": ""}
            else:
                update |= {"next": "context_analyst", "instruction": (
                    "Say what the assistant can and cannot do about this request.")}
        elif choice.next == "finish" and state.get("wants_actions") and not state.get("planned"):
            # action ideas written as prose are not drafts: nobody could approve them
            update |= {"next": "action_planner", "instruction": (
                "Draft the actions the user asked for, using the customer ids in the reports.")}
        if update["next"] == "action_planner":
            update["planned"] = True
        return update

    def specialist(name: str):
        def node(state: State):
            tools = {t.name: t for t in toolsets[name]}
            model = llm.bind_tools(list(tools.values()))
            messages = [SystemMessage(PROMPTS[name]),
                        HumanMessage(briefing(state) + f"\n\nYour task: {state.get('instruction', '')}")]
            log, results, evidence, pending = [], [], [], state.get("pending", [])
            report, nudged = "stopped: too many tool calls", False
            for _ in range(MAX_TOOL_ROUNDS):
                reply = model.invoke(messages)
                messages.append(reply)
                if not reply.tool_calls:
                    if not log and not nudged:  # an answer without a tool is a guess
                        nudged = True
                        messages.append(HumanMessage("Call one of your tools first. Do not answer from memory."))
                        continue
                    report = _text(reply) if log else "called no tool, so its answer was discarded"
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
                    if ok:
                        evidence.append(results[-1])
                    messages.append(ToolMessage(out, tool_call_id=call["id"]))
            text = f"[{name}] {report}"
            if results:
                text += "\nTool results:\n" + "\n".join(results)
            return {"reports": [text], "tool_log": log, "evidence": evidence, "pending": pending}

        return node

    def reviewer(state: State):
        if not state.get("evidence"):  # nothing to write from, so the LLM is not asked
            failed = [r for r in state.get("reports", []) if "ERROR" in r]
            why = " Last error: " + failed[-1].split("ERROR: ")[-1].splitlines()[0] if failed else ""
            return {"answer": NO_EVIDENCE + why, "unsupported": []}
        reply = llm.invoke([SystemMessage(PROMPTS["reviewer"]), HumanMessage(briefing(state))])
        answer = _text(reply)
        # specialists' prose does not count as evidence: a model may have made it up
        evidence = "\n".join([state["question"], cutoff or "", SALES_PERIOD, *state.get("evidence", []),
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
