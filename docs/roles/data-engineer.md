# InsightOS for a data engineer role

**The question:** can a million raw rows be loaded into a warehouse so that
every total can be trusted, and loaded again without breaking anything?

## Start here

| Skill | Where to look |
| --- | --- |
| Data contract and row accounting | [Data contract](../data-contract.md) |
| Staging, star schema, load procedures | [sql/](../../sql), [Module 3](../module3-sql-powerbi.md) |
| Automated build and checks on SQL Server 2022 and 2025 | [sql-server.yml](../../.github/workflows/sql-server.yml) |
| Containerised service | [Dockerfile](../../Dockerfile), [Module 4](../module4-api.md) |

## What it does

- **Loads 1,003,434 sales lines** through text staging tables, where bad values
  are caught before they reach the star schema.
- **Can be re-run safely.** CI runs the whole load twice and fails if any row
  count changes.
- **Reconciles 13 control totals** between Python and SQL Server. The load fails
  if one differs.
- **Enforces rules in the database.** A trigger blocks invalid status changes and
  writes an audit row for each valid one.

## Problems solved

- 170 pairs of product codes differ only by upper and lower case. A default
  collation would have merged them.
- UTF-8 bulk loading is Windows-only, so files are written as UTF-16, which
  loads on both Windows and Linux.

## Not claimed

This is a batch load started by a command or by CI. There is no scheduler, no
streaming, no incremental load and no cloud warehouse.
