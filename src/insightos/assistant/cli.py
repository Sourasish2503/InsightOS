"""Ask the assistant a question.

    python -m insightos.assistant.cli "Which customers are most likely to churn?"

Needs GROQ_API_KEY (environment or .env) and the built data and model. SQL
questions also need INSIGHTOS_SQL_CONN.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import uuid
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from insightos.assistant.db import SqlServerDB
from insightos.assistant.graph import build_graph
from insightos.assistant.risk import RiskTable

DEFAULT_MODEL = "openai/gpt-oss-120b"


def load_env(path: str = ".env") -> None:
    p = Path(path)
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#") and value.strip():
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def make_parts():
    """Model, risk table and database from the environment."""
    load_env()
    if not os.environ.get("GROQ_API_KEY"):
        raise SystemExit("GROQ_API_KEY is not set. Put it in .env (git-ignored).")
    from langchain_groq import ChatGroq

    llm = ChatGroq(model=os.environ.get("INSIGHTOS_LLM_MODEL", DEFAULT_MODEL),
                   temperature=0, max_retries=6)
    conn = os.environ.get("INSIGHTOS_SQL_CONN")
    return llm, RiskTable.load(), SqlServerDB(conn) if conn else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question")
    ap.add_argument("--checkpoints", default="data/processed/assistant.sqlite")
    args = ap.parse_args(argv)

    llm, risk, db = make_parts()
    conn = sqlite3.connect(args.checkpoints, check_same_thread=False)
    graph = build_graph(llm, risk, db, checkpointer=SqliteSaver(conn))
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}

    out = graph.invoke({"question": args.question}, config)
    print(out.get("answer", ""))
    if "__interrupt__" in out:
        actions = out["__interrupt__"][0].value["actions"]
        print("\nDrafted actions:")
        for i, a in enumerate(actions):
            print(f"  [{i}] {json.dumps(a)}")
        picked = input("Numbers to approve (e.g. 0,2), or Enter for none: ")
        approve = [int(x) for x in picked.replace(" ", "").split(",") if x.isdigit()]
        who = input("Your name: ") if approve else ""
        out = graph.invoke(Command(resume={"approve": approve, "decided_by": who}), config)
        print("\n".join(out["saved"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
