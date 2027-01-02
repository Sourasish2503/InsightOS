# Module 3: SQL Server and Power BI

A SQL Server star schema loaded from the Python outputs, with data-quality checks
that fail the load if Python and SQL disagree, plus the Power BI model and DAX.

**Tested:** every SQL script, on SQL Server 2022 and 2025 (Linux) in GitHub Actions, twice per run on each.
**Power BI:** the [report](../powerbi/InsightOS.pbix) was built by hand in Power BI Desktop;
its Data check page shows nine totals matching SQL Server.

**Fixed:** on SQL Server 2025 on Windows, the bulk load failed with error 7301 when the row
terminator was `'\r\n'`. `sql/03_load_staging.sql` now gives it as bytes, `'0x0d000a00'`. With
it, all five files loaded in full on SQL Server 2025 on Windows and the totals matched (2 January 2027).

## Run it

```bash
python -m insightos.export_sql          # data/export/*.csv + reports/control_totals.json
bash scripts/sql_server_check.sh        # Linux or Codespace with Docker: full build + checks
```

On Windows with SQL Server and SSMS, see [powerbi/model-spec.md](powerbi/model-spec.md), section 1.

## Code map

| File | Job |
| --- | --- |
| `src/insightos/export_sql.py` | CSVs for BULK INSERT, plus control totals in exact decimals |
| `sql/00_database.sql` to `05_ml_dq_tables.sql` | Database, schemas, staging, star schema, ML and DQ tables |
| `sql/06_views.sql` | `rpt` views for Power BI and the assistant |
| `sql/07_procedures.sql` | Load procedures, retention-action trigger, data-quality procedure |
| `sql/08_run_load.sql`, `sql/run_all.sql` | Run everything in order |
| `scripts/sql_server_check.sh` | Builds in a SQL Server container (2022, or 2025 with `MSSQL_VERSION=2025`), runs twice, tests the trigger |
| `.github/workflows/sql-server.yml` | Rebuilds from the UCI file, then runs the script above |
| `docs/powerbi/` | Model spec, relationships, DAX measures, reconciliation targets |

## Design

```
stg (text, reloaded each run)  ->  core (star schema)  ->  rpt (views)  ->  Power BI / assistant
                                   ml (predictions, segments, retention actions)
                                   dq (check results)
```

- **Staging is all text.** Bad values are caught with `try_convert` before anything loads,
  instead of a bulk insert failing halfway.
- **Star schema.** `fact_sales` (1,003,434 lines) and `fact_cancellations` (19,104) share
  `dim_date`, `dim_customer`, `dim_product` and `dim_country`. Revenue is a persisted computed
  column, so it always equals quantity × unit price.
- **Unknown customer = -1.** 22.6% of sales lines have no customer id. They point to a -1 row,
  so every fact row joins and totals stay complete.
- **Re-runnable.** Tables are created only if missing, dimensions are upserted with `merge`,
  facts are rebuilt inside one transaction. CI runs the whole build twice and checks that
  every row count is identical. This fixes the primary-key re-run errors from earlier SQL work.
- **Retention actions** (written by the Module 6 assistant): a trigger allows only
  proposed → approved / rejected and approved → done, and writes every change to an audit table.
  A filtered unique index allows one open action of each type per customer.

## Data-quality checks

`dq.usp_run_checks` stores one row per check in `dq.check_results` and throws if any
`error` check fails. From the latest CI run:

| Check | Result |
| --- | --- |
| 13 Python control totals = SQL totals | All equal, revenue to the penny (£19,645,617.807) |
| Staging rows = fact rows (sales, cancellations) | 1,003,434 and 19,104 |
| Monthly view adds up to the fact table | Equal |
| Risk bands do not overlap | Low ≤ 0.3223 < Medium 0.3227–0.6448 < High ≥ 0.6452 |
| Every scored customer has a segment and bought before the cutoff | 0 exceptions |
| Warning: sales reversed by a later exact cancellation | 9,229 lines, £731,340 |
| Warning: stock codes that differ only by case | 340 codes (170 pairs) |
| Warning: cancellation with a positive quantity | 1 |

## Problems found and how they were fixed

| Problem | Effect if missed | Fix |
| --- | --- | --- |
| 170 pairs of stock codes differ only by case (`15056BL`, `15056bl`) | SQL and Power BI compare text without case: 4,903 products would become 4,732, and a Power BI relationship on stock code would fail | Case-sensitive collation on stock code; every relationship uses integer keys |
| `47503J` and `47503J ` (trailing space) | SQL Server ignores trailing spaces, so the unique key would reject one | Export strips trailing spaces; all three tools count 4,902 products |
| `codepage = '65001'` (UTF-8) is Windows-only | Load fails on Linux, or 78 accented descriptions garble on Windows without it | UTF-16 files with `datafiletype = 'widechar'`, which work on both |
| Default row terminator means CRLF on Windows, LF on Linux | A hidden carriage return on the last column: every prediction row failed conversion, and country names would have loaded with it silently | CRLF files and an explicit row terminator; the load now refuses text containing stray CR or LF |
| `rowterminator = '\r\n'` fails on SQL Server 2025 on Windows | Error 7301, and nothing loads | The same CRLF written as UTF-16 bytes, `'0x0d000a00'`; CI now tests 2022 and 2025 |
| `sqlcmd` starts with `QUOTED_IDENTIFIER OFF` | Indexes on computed columns and filtered indexes are refused | `set quoted_identifier on` at the start of the scripts |
| Dec 2011 has only 9 days of data | The view showed year-on-year growth of −20.8% | Growth left blank for incomplete months; Power BI's `Revenue LY` compares the same days |
| Some orders were cancelled minutes after being placed | 80,995 paper craft birdies ranked #4 on revenue, with £0 net | Gross and net revenue side by side; net rank puts it at #4,882 |

## Known limit: reversed orders

Cleaning keeps sales and their cancellations as separate rows, so a reversed order still
counts in the churn features. Customer 12346 is a "Champion" mainly because of a £77,184 order
cancelled 16 minutes later. Removing exactly reversed pairs before building features would
change Module 1 and 2 results. It was left as it is and listed as a limit.

## Interview points

- Why staging is all text, and where bad values get caught.
- How the load stays re-runnable, and how CI proves it (two runs, identical counts).
- Why Python, SQL and Power BI are reconciled, and what the check caught (products 4,903 → 4,902).
- Collation: why case-insensitive comparison would have merged 170 product pairs.
- The cross-platform BULK INSERT details (UTF-16, explicit row terminator) and how CI found each one.
- Gross vs net revenue, and the partial-month trap in year-on-year growth.
- Why the trigger enforces status changes in the database, not only in the assistant's code.
