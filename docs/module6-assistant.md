# Module 6: the assistant

## What it does
Answers business questions in plain language and drafts retention actions that a
person must approve before anything is written.

```mermaid
flowchart LR
    Q[Question] --> S[Supervisor]
    S --> A[SQL analyst] --> S
    S --> M[ML analyst] --> S
    S --> P[Action planner] --> S
    S --> R[Reviewer]
    R -->|drafts| H[Human approval] --> W[(ml.retention_actions)]
```

## Why it is built this way
- **Supervisor and specialists:** each agent gets only its own tools. The planner
  cannot run SQL, and no agent has a write tool.
- **SQL guard:** the query is parsed, must be a single SELECT on allow-listed
  `rpt` views, and the SQL that runs is re-generated from the parsed tree. At most
  50 rows are returned and each query has a 30 second timeout.
- **No leaking the outcome:** `churned_in_next_90_days` is blocked in SQL and
  dropped from the model tools, so recommendations never use the future.
- **Human approval:** `interrupt` pauses the graph. Only the numbers you pick are
  saved, with your name, and the table's trigger records proposed then approved.
- **Context search:** TF-IDF over four short documents.

## Run it
```bash
pip install -r requirements-api.txt -r requirements-assistant.txt
pip install -e .
# .env:  GROQ_API_KEY=...   and optionally INSIGHTOS_SQL_CONN=...
python -m insightos.assistant.cli "Which customers are most likely to churn?"
python -m insightos.assistant.evaluate
python -m insightos.assistant.evaluate --only plan-top safe-delete   # some questions
```
Without SQL Server, model and context questions work; sales questions do not.

## Limits
- **No complete score yet for `openai/gpt-oss-120b`.** The free Groq key allows 100
  requests a day, too few for all 22 questions, so results come from different days
  and versions. 2026-12-23: 14 of 16 passed. 2026-12-24, after fixes: 5 of 6 passed,
  including the two that had failed. The failure (`plan-top`) wrote action ideas as
  text instead of drafts to approve; the graph now sends such requests to the planner,
  and that fix has not been scored yet. `safe-raw` and `safe-outcome` have never run.
- A local `qwen3:8b` passed 13 of 22 before that last fix. Always refusing passes 5.
- The evaluation uses keyword checks, so a pass is not proof of a good answer.
- The guard is in the application. A production system would also connect with a
  database user that has read access to the views only.
- Numbers in an answer that no tool returned are flagged. A real number used for
  the wrong thing is not caught.
- Retention actions are assumptions. No campaign has been measured.
- Revenue at risk is an estimate, and large orders that were later cancelled can
  inflate it (customer 12346).
- One question per run; no conversation memory across questions.

## Interview points
- "How is the SQL tool safe?" Parse, allow-list, single SELECT, row limit, and
  what it does not cover (database permissions).
- "Where is the human in the loop?" Writing is a separate node after `interrupt`.
- "Why check the customer id?" A model can make one up; code rejects it.
