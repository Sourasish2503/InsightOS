"""Runs only against a real SQL Server (INSIGHTOS_SQL_CONN), as in CI."""
import os
import re

import pytest

pytest.importorskip("sqlglot")
CONN = os.environ.get("INSIGHTOS_SQL_CONN")
pytestmark = pytest.mark.skipif(not CONN, reason="no SQL Server configured")


def test_every_documented_view_column_exists():
    from insightos.assistant.db import SqlServerDB
    from insightos.assistant.retrieval import CONTEXT_DIR
    from insightos.assistant.sql_guard import ALLOWED_VIEWS

    db = SqlServerDB(CONN)
    documented = dict(re.findall(r"^rpt\.(\w+): (.+)$", (CONTEXT_DIR / "views.md").read_text(), re.M))
    assert set(documented) == set(ALLOWED_VIEWS)
    for view, columns in documented.items():
        cols = ", ".join(f"[{c.strip()}]" for c in columns.split(","))
        assert db.query(f"select top 1 {cols} from rpt.{view}")["rows"], view


def test_approved_action_is_saved_once():
    from insightos.assistant.db import SqlServerDB

    db = SqlServerDB(CONN)
    top = db.query("select top 1 customer_id from rpt.vw_customer_risk order by churn_probability")
    action = [{"customer_id": int(top["rows"][0][0]), "action_type": "email", "reason": "ci test"}]
    assert db.save_approved_actions(action, "2011-09-10", "ci")[0].startswith("saved")
    assert db.save_approved_actions(action, "2011-09-10", "ci")[0].startswith("not saved")
