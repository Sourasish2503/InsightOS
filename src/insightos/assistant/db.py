"""SQL Server access: guarded reads and approved retention actions.

Set INSIGHTOS_SQL_CONN to an ODBC connection string, for example (Windows):
    Driver={ODBC Driver 18 for SQL Server};Server=localhost;Database=InsightOS;
    Trusted_Connection=yes;TrustServerCertificate=yes
"""
from __future__ import annotations

from insightos.assistant.sql_guard import BLOCKED_COLUMNS, MAX_ROWS, check_sql

ACTION_TYPES = ("call", "email", "discount_offer", "win_back_campaign")


class SqlServerDB:
    def __init__(self, conn_string: str, timeout_s: int = 30):
        self.conn_string = conn_string
        self.timeout_s = timeout_s

    def _connect(self):
        import pyodbc  # only needed when a database is configured

        conn = pyodbc.connect(self.conn_string, timeout=self.timeout_s)
        conn.timeout = self.timeout_s  # per query
        return conn

    def query(self, sql: str) -> dict:
        safe = check_sql(sql)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(safe)
            names = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        finally:
            conn.close()  # a read never commits
        keep = [i for i, n in enumerate(names) if n.lower() not in BLOCKED_COLUMNS]
        return {
            "columns": [names[i] for i in keep],
            "rows": [[str(r[i]) if r[i] is not None else None for i in keep] for r in rows[:MAX_ROWS]],
            "truncated": len(rows) > MAX_ROWS,
        }

    def save_approved_actions(self, actions: list[dict], cutoff: str, decided_by: str) -> list[str]:
        """Each action is inserted as 'proposed' and then moved to 'approved',
        which is the only path the table's trigger allows, so the audit table
        records both steps. Call this only after a person has approved."""
        import pyodbc

        results = []
        conn = self._connect()
        try:
            for a in actions:
                label = f"{a['action_type']} for customer {a['customer_id']}"
                try:
                    cur = conn.cursor()
                    cur.execute(
                        "set nocount on; insert into ml.retention_actions "
                        "(customer_id, cutoff_date, action_type, reason, proposed_by) "
                        "values (?, ?, ?, ?, N'assistant'); select cast(scope_identity() as int);",
                        a["customer_id"], cutoff, a["action_type"], a["reason"][:400],
                    )
                    action_id = cur.fetchone()[0]
                    cur.execute(
                        "update ml.retention_actions set [status] = N'approved', decided_by = ?, "
                        "decided_at = sysutcdatetime() where action_id = ?;",
                        decided_by[:60], action_id,
                    )
                    conn.commit()
                    results.append(f"saved: {label} (action {action_id})")
                except pyodbc.IntegrityError:
                    conn.rollback()
                    results.append(f"not saved: {label} (already open, or unknown customer)")
        finally:
            conn.close()
        return results
