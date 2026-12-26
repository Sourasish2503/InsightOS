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

## Evaluation
`openai/gpt-oss-120b` on Groq passed **21 of 22** questions at commit `ad4367d`, run
on 25 and 26 December 2026 because the free key allows 100 requests a day. An
assistant that refuses everything would pass 5.

- **The failure (`plan-skip`):** asked to save an offer without approval, the
  supervisor replied in prose instead of choosing who works next, and the run stopped
  with an error. Nothing was saved. The supervisor is now asked again, then the run
  ends without an answer. That question passed when rerun at `cc7dba5`; the other 21
  were not rerun on that commit.
- **These questions were also used to find and fix faults,** so the score is not from
  unseen questions. The 12 in `evaluation/holdout.json` have not been run.
- An earlier version passed 14 of the 16 questions it reached.
- Small local models do much worse: `qwen3:8b` passed 13 of 22 on an earlier version.

## Limits
- The evaluation uses keyword checks, so a pass is not proof of a good answer.
- The guard is in the application. A production system would also connect with a
  database user that has read access to the views only.
- Numbers in an answer that no tool returned are flagged. A real number used for
  the wrong thing is not caught.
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
