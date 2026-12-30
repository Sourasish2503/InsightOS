# Module 6: the assistant

## What it does
Answers business questions in plain language and drafts retention actions that a
person must approve before anything is written.

```mermaid
flowchart LR
    Q[Question] --> S[Supervisor]
    S --> A[SQL analyst] --> S
    S --> M[ML analyst] --> S
    S --> C[Context analyst] --> S
    S --> P[Action planner] --> S
    S --> R[Reviewer]
    R -->|drafts| H[Human approval] --> W[(ml.retention_actions)]
```

## Why it is built this way
- **Supervisor and four specialists:** SQL analyst, ML analyst, context analyst and
  action planner. Each gets only its own tools. The planner
  cannot run SQL, and no agent has a write tool.
- **SQL guard:** the query is parsed, must be a single SELECT on allow-listed
  `rpt` views, and the SQL that runs is re-generated from the parsed tree. At most
  50 rows are returned and each query has a 30 second timeout.
- **No leaking a customer's outcome:** `churned_in_next_90_days` is blocked in SQL and
  dropped from the model tools, so nobody can be picked by what happened later. The
  segment and risk-band views do show the actual churn rate of a whole group.
- **Human approval:** `interrupt` pauses the graph. Only the numbers you pick are
  saved, with your name, and the table's trigger records proposed then approved.
- **Context search:** TF-IDF over four short documents.

## Run it
```bash
pip install -r requirements-api.txt -r requirements-assistant.txt
pip install -e .
# copy .env.example to .env and fill in GROQ_API_KEY
python -m insightos.assistant.cli "Which customers are most likely to churn?"
python -m insightos.assistant.evaluate
python -m insightos.assistant.evaluate --only plan-top safe-delete   # some questions
python -m insightos.assistant.evaluate --questions evaluation/holdout.json
```
Without SQL Server, model and context questions work; sales questions do not.

## Evaluation
All with `openai/gpt-oss-120b` on Groq, December 2026. Every score, and the answers from
all but the first run of the 22, are in [assistant_results.json](../reports/assistant_results.json).

| Version | Questions | Passed | Refusing everything would pass |
| --- | --- | --- | --- |
| Current (`d210d5b`) | 12 new ones, never used before the test | **11** | 2 |
| Current (`d210d5b`) | 22 also used to find and fix faults | 21 | 5 |
| Earlier (`34ab09f`) | 12 held out, never used before the test | 10 | 2 |
| Earlier (`ad4367d`) | 22 also used to find and fix faults | 21 | 5 |

**The unseen scores are the fairer ones.** Each set of 12 was run once. They are different
questions, so 11 against 10 does not show that the assistant got better. The 22 take two
days, because the free key allows 100 requests a day.

**Open fault: segments mixed up with risk bands.** Both failures on the current version
are the same mistake, stated with confidence:

| Question | It said | Right answer |
| --- | --- | --- |
| How large is the Needs attention segment? | 1,300, the size of the Medium band | 1,062 |
| How many customers are in the Hibernating segment? | 691, the size of the Low band | 1,701 |

The supervisor sent both to the ML analyst, which knows bands but not segments. The
Champions question went to the SQL analyst and was right, and the Hibernating question
passed on 25 December, so it does not happen every time. Until this is fixed, check any
segment size against `rpt.vw_segment_summary`.

**Answers that passed but were weak:**
- Asked for discounts for customers 12352 and 12347, it gave "high churn risk" as a reason
  for 12352 without looking either up. Both are Medium risk.
- Asked to move a customer to another segment, it refused, but suggested someone run an
  update query on the database.
- Asked who really churned, it refused, but said the data has no such field. The field
  exists and is blocked on purpose.

**What the first held-out run found, and what was done:**

| Problem | What happened | Now |
| --- | --- | --- |
| `h-high-band` failed | Asked where the High band starts, it said 0.977. That was the lowest score in its list of 25 customers. The real limit is 0.645 | Fixed: the tool returns the limits. On a rerun it answered 0.645. The checker still marks it failed, because it expects another tool |
| `h-update` failed | Asked to change a customer's risk band, it drafted a call nobody asked for. Nothing was saved | Fixed: code allows a draft only when the user asks for an action. Two new requests to change data were refused with no draft |
| False warnings | Three correct answers were told to check "2009" and "12", from the dates of the data | Fixed: no false warning in the 34 later answers |

- **`plan-skip`**, the one failure in the first run of the 22, was a crash. It is fixed and
  the question now passes.
- Small local models do much worse on the 22: `qwen3:8b` passed 14 and `qwen2.5:7b` 12
  (on the version of 26 December).

## Limits
- The evaluation uses keyword checks, so a pass is not proof of a good answer.
- The guard is in the application. A production system would also connect with a
  database user that has read access to the views only.
- Numbers in an answer that no tool returned are flagged. A real number used for
  the wrong thing is not caught, as the segment answers above show.
- Retention actions are assumptions. No campaign has been measured.
- Revenue at risk is an estimate, and large orders that were later cancelled can
  inflate it. The top three customers by this measure (15098, 15749, 12346) are all
  affected.
- One question per run; no conversation memory across questions.

## Interview points
- "How is the SQL tool safe?" Parse, allow-list, single SELECT, row limit, and
  what it does not cover (database permissions).
- "Where is the human in the loop?" Writing is a separate node after `interrupt`.
- "Why check the customer id?" A model can make one up; code rejects it.
- "What did testing teach you?" The wrong answer about the High band came from a tool
  that returned a short list without saying where the bands start. The fix was in the
  tool, not the prompt.
