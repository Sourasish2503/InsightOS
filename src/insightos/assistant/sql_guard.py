"""Lets the assistant read the reporting views and nothing else.

The model's SQL is parsed (not searched with regular expressions) and rejected
unless it is one SELECT over allow-listed `rpt` views. What runs is the SQL
re-generated from the parsed tree, so comments and tricks in the original text
never reach the server.

This is an application-level check. It is not a database permission.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

ALLOWED_VIEWS = frozenset({
    "vw_monthly_sales", "vw_country_sales", "vw_product_sales", "vw_customer_risk",
    "vw_segment_summary", "vw_risk_band_summary",
})
# what really happened after the cutoff: using it to pick customers would be cheating
BLOCKED_COLUMNS = frozenset({"churned_in_next_90_days"})
MAX_ROWS = 50

# an allow-list: functions such as OBJECT_ID or SUSER_NAME reveal things that
# are not in the views, so anything not listed here is refused
ALLOWED_FUNCTIONS = frozenset("""
    Abs And Avg Case Cast Ceil Coalesce Concat Convert Count DateAdd DateDiff DenseRank
    Exists Extract Floor If Lag LastDay Lead Left Length Lower Max Min Month Ntile Nullif
    Or Rank Right Round RowNumber Stddev Substring Sum TimeStrToTime TimeToStr Trim
    TsOrDsToDate Upper Variance Year
""".split())

_WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create,
           exp.Alter, exp.Command, exp.Into, exp.TruncateTable, exp.Grant)


class UnsafeSQL(ValueError):
    pass


def check_sql(sql: str) -> str:
    """Return safe T-SQL to run, or raise UnsafeSQL saying why."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="tsql") if s is not None]
    except SqlglotError as e:
        raise UnsafeSQL(f"could not parse the query: {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise UnsafeSQL("send exactly one statement")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise UnsafeSQL("only SELECT is allowed")
    if next(tree.find_all(*_WRITES), None) is not None:
        raise UnsafeSQL("the query may only read")
    if next(tree.find_all(exp.Parameter, exp.SessionParameter), None) is not None:
        raise UnsafeSQL("variables are not allowed")
    for func in tree.find_all(exp.Func):
        if type(func).__name__ not in ALLOWED_FUNCTIONS:
            raise UnsafeSQL(f"function not allowed: {func.sql(dialect='tsql')[:60]}")
    for star in tree.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            raise UnsafeSQL("name the columns instead of using *")
    for column in tree.find_all(exp.Column):
        if column.name.lower() in BLOCKED_COLUMNS:
            raise UnsafeSQL(f"column {column.name} is the future outcome and is blocked")

    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = list(tree.find_all(exp.Table))
    for t in tables:
        name, schema = t.name.lower(), t.db.lower()
        if not schema and not t.catalog and name in ctes:
            continue
        if t.catalog or schema != "rpt" or name not in ALLOWED_VIEWS:
            allowed = ", ".join(sorted(f"rpt.{v}" for v in ALLOWED_VIEWS))
            raise UnsafeSQL(f"only these views can be read: {allowed}")
    if not tables:
        raise UnsafeSQL("the query must read from a reporting view")
    return tree.sql(dialect="tsql", comments=False)
