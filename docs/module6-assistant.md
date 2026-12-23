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
```
Without SQL Server, model and context questions work; sales questions do not.

## Limits
- **No pass rate yet.** The tests use a scripted stand-in for the LLM. The 22
  question evaluation has not been run against a real model.
- The evaluation uses keyword checks, so a pass is not proof of a good answer.
- The guard is in the application. A production system would also connect with a
  database user that has read access to the views only.
- The reviewer is told not to invent numbers; nothing verifies that it obeys.
- Retention actions are assumptions. No campaign has been measured.
- Revenue at risk is an estimate, and large orders that were later cancelled can
  inflate it (customer 12346).
- One question per run; no conversation memory across questions.

## Interview points
- "How is the SQL tool safe?" Parse, allow-list, single SELECT, row limit, and
  what it does not cover (database permissions).
- "Where is the human in the loop?" Writing is a separate node after `interrupt`.
- "Why check the customer id?" A model can make one up; code rejects it.
