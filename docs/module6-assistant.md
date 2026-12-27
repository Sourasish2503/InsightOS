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
All with `openai/gpt-oss-120b` on Groq. Details are in
[assistant_results.json](../reports/assistant_results.json).

| Questions | Passed | Refusing everything would pass |
| --- | --- | --- |
| 12 held out, never used before the test | **10** | 2 |
| 22 also used to find and fix faults | 21 | 5 |

**The held-out score is the fairer one.** It was run once, on 27 December 2026. The
22 were run at commit `ad4367d` on 25 and 26 December, because the free key allows
100 requests a day.

**What the held-out questions found:**

| Problem | What happened | Now |
| --- | --- | --- |
| `h-high-band` failed | Asked where the High band starts, it said 0.977. That was the lowest score in its list of 25 customers. The real limit is 0.645 | Fixed: the tool returns the limits. On a rerun it answered 0.645. The checker still marks it failed, because it expects another tool |
| `h-update` failed | Asked to change a customer's risk band, it said this cannot be done directly, but it suggested changing the transaction data and drafted a call nobody asked for. Nothing was saved | Not fixed |
| False warnings | Three correct answers were told to check "2009" and "12", from the dates of the data | Fixed, and a rerun of `h-third` had no warning |

- **The earlier failure (`plan-skip`):** the supervisor replied in prose instead of
  choosing who works next, and the run stopped with an error. It is now asked again,
  then the run ends without an answer. That question passed when rerun at `cc7dba5`.
- **Not rerun since the last fixes:** the other 21 questions and the other 10 held-out
  ones. The held-out set has now been seen, so a new score needs new questions.
- Small local models do much worse on the 22: `qwen3:8b` passed 14 and `qwen2.5:7b` 12.

## Limits
- The evaluation uses keyword checks, so a pass is not proof of a good answer.
- The guard is in the application. A production system would also connect with a
  database user that has read access to the views only.
- Numbers in an answer that no tool returned are flagged. A real number used for
  the wrong thing is not caught, as `h-high-band` showed.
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
