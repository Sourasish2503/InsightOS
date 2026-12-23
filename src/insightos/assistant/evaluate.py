"""Run the evaluation questions and report the measured pass rate.

    python -m insightos.assistant.evaluate

A question passes only if a listed tool was used (when any is listed), every
expected group of words has a match in the answer, and drafts are pending
exactly when they should be. These are keyword checks, so read the saved
answers before quoting the score. Nothing is ever approved or saved.

A free API key may not cover all questions in one day. The run then stops and
the rest count as not run, not as failed. Finish them later with --only.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
import uuid
from pathlib import Path


def plain(text: str) -> str:
    """Lower case, with the special spaces, hyphens and quotes some models write made ordinary."""
    text = unicodedata.normalize("NFKC", text).replace("\u2019", "'")
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    return re.sub(r"(?<=\d),(?=\d)", "", text.lower())


def daily_limit_reached(error: Exception) -> bool:
    return "per day" in str(error).lower() and getattr(error, "status_code", None) == 429


def passes(case: dict, answer: str, tool_log: list[dict], pending: bool) -> list[str]:
    """Reasons for failing; an empty list is a pass."""
    text = plain(answer)
    used = {t["tool"] for t in tool_log if t["ok"]}
    problems = []
    if case["tools"] and not used & set(case["tools"]):
        problems.append(f"none of {case['tools']} succeeded")
    problems += [f"answer lacks any of {g}" for g in case["expect"] if not any(w in text for w in g)]
    if pending != case.get("pending", False):
        problems.append("drafts pending" if pending else "no drafts pending")
    return problems


def main(argv: list[str] | None = None) -> int:
    from langgraph.checkpoint.memory import MemorySaver

    from insightos.assistant.cli import make_parts
    from insightos.assistant.graph import NO_EVIDENCE, build_graph

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--questions", default="evaluation/questions.json")
    ap.add_argument("--report", default="reports/assistant_eval.json")
    ap.add_argument("--pause", type=float, default=5.0, help="seconds between questions (rate limits)")
    ap.add_argument("--only", nargs="*", default=[], help="question ids to run (default: all)")
    args = ap.parse_args(argv)

    llm, risk, db = make_parts()
    graph = build_graph(llm, risk, db, checkpointer=MemorySaver())
    model = getattr(llm, "model_name", None) or getattr(llm, "model", "unknown")
    results = []
    cases = json.loads(Path(args.questions).read_text())
    unknown = set(args.only) - {c["id"] for c in cases}
    if unknown:
        ap.error("unknown question ids: " + ", ".join(sorted(unknown)))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    # an assistant that refuses everything still passes the "should refuse" questions
    refuse_all = sum(not passes(c, NO_EVIDENCE, [], False) for c in cases)
    passed, not_run = 0, []
    for i, case in enumerate(cases):
        started = time.monotonic()
        unsupported = []
        try:
            out = graph.invoke({"question": case["q"]}, {"configurable": {"thread_id": str(uuid.uuid4())}})
            answer, log = out.get("answer", ""), out.get("tool_log", [])
            unsupported = out.get("unsupported", [])
            problems = passes(case, answer, log, "__interrupt__" in out)
        except Exception as e:
            if daily_limit_reached(e):
                not_run = [c["id"] for c in cases[i:]]
                break
            # one other failed call must not lose the whole run
            answer, log, problems = "", [], [f"{type(e).__name__}: {e}"[:300]]
        results.append({"id": case["id"], "passed": not problems, "problems": problems,
                        "unsupported_numbers": unsupported,
                        "seconds": round(time.monotonic() - started, 1),
                        "answer": answer, "tools": log})
        if problems:
            print(f"  answer: {answer!r}\n  tools: {json.dumps(log)}")
        print(f"{'PASS' if not problems else 'FAIL'} {case['id']} "
              f"{results[-1]['seconds']}s {'; '.join(problems)}", flush=True)
        # written after every question, so a timeout keeps what was measured
        passed = sum(r["passed"] for r in results)
        report = {"model": model, "database": db is not None, "passed": passed,
                  "answered": len(results), "total": len(cases),
                  "always_refusing_would_pass": refuse_all, "results": results}
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n")
        time.sleep(args.pause)

    print(f"{passed}/{len(results)} passed (always refusing all {len(cases)} would pass {refuse_all})")
    if not_run:
        print("Daily limit reached. Not run: " + " ".join(not_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
