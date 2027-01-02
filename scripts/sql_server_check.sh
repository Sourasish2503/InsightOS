#!/usr/bin/env bash
# Build the InsightOS database in a SQL Server container and check it.
# The version is 2022 unless MSSQL_VERSION says otherwise (MSSQL_VERSION=2025).
#
# Needs: Docker, and data/export/ filled by `python -m insightos.export_sql`.
# Used by .github/workflows/sql-server.yml; also works in a Codespace or on
# any Linux/macOS machine with Docker.
#
# What it checks:
#   1. sql/run_all.sql runs without errors (load + data-quality checks)
#   2. a second run gives exactly the same row counts (idempotent)
#   3. the retention-action trigger allows good status changes, blocks bad
#      ones, and writes the audit trail
#
# The sa password is random for each run and never written to a file.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CONTAINER="insightos-mssql"
MSSQL_VERSION="${MSSQL_VERSION:-2022}"
IMAGE="mcr.microsoft.com/mssql/server:${MSSQL_VERSION}-latest"
DB="InsightOS"
OUT_DIR="${REPO_DIR}/reports/sql_check"
if [[ "${MSSQL_VERSION}" != "2022" ]]; then OUT_DIR="${OUT_DIR}_${MSSQL_VERSION}"; fi
mkdir -p "${OUT_DIR}"

if [[ ! -f "${REPO_DIR}/data/export/sales.csv" ]]; then
  echo "data/export/sales.csv is missing. Run: python -m insightos.export_sql" >&2
  exit 1
fi

# KEEP_CONTAINER=1 leaves the database running on 127.0.0.1:1433 for later
# steps; the caller then supplies SA_PASSWORD.
SA_PASSWORD="${SA_PASSWORD:-Ins-$(openssl rand -hex 12)-9a!}"
PORT_ARGS=()
if [[ "${KEEP_CONTAINER:-0}" == "1" ]]; then PORT_ARGS=(-p 127.0.0.1:1433:1433); fi
if [[ -n "${GITHUB_ACTIONS:-}" ]]; then echo "::add-mask::${SA_PASSWORD}"; fi

cleanup() { docker rm -f "${CONTAINER}" >/dev/null 2>&1 || true; }
if [[ "${KEEP_CONTAINER:-0}" != "1" ]]; then trap cleanup EXIT; fi
cleanup

echo "== starting ${IMAGE}"
docker run -d --name "${CONTAINER}" "${PORT_ARGS[@]}" \
  -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD="${SA_PASSWORD}" -e MSSQL_PID=Developer \
  -v "${REPO_DIR}:/repo:ro" \
  "${IMAGE}" >/dev/null

# sqlcmd lives in mssql-tools18 in current images, mssql-tools in older ones
SQLCMD="/opt/mssql-tools18/bin/sqlcmd"
docker exec "${CONTAINER}" test -x "${SQLCMD}" 2>/dev/null || SQLCMD="/opt/mssql-tools/bin/sqlcmd"

sql() {  # run a query, fail on any error
  docker exec -w /repo/sql "${CONTAINER}" "${SQLCMD}" -S localhost -U sa -P "${SA_PASSWORD}" \
    -C -b -I -W -s "|" "$@"
}

echo "== waiting for sql server"
for i in $(seq 1 60); do
  if sql -Q "set nocount on; select 1" >/dev/null 2>&1; then break; fi
  if [[ $i -eq 60 ]]; then docker logs "${CONTAINER}" | tail -40; echo "sql server did not start" >&2; exit 1; fi
  sleep 2
done

sql -h -1 -Q "set nocount on; select @@version" | head -1

run_all() {  # $1 = label
  echo "== run_all.sql (${1})"
  local log="${OUT_DIR}/run_all_${1}.log"
  if ! sql -i run_all.sql -v DatabaseName="${DB}" DataDir="/repo/data/export/" >"${log}" 2>&1; then
    grep -E "^Msg |^Sqlcmd: Error|failed" -A2 "${log}" | head -40 | while IFS= read -r line; do
      if [[ -n "${GITHUB_ACTIONS:-}" ]]; then echo "::error title=run_all.sql (${1})::${line}"; else echo "${line}"; fi
    done
    tail -60 "${log}"
    exit 1
  fi
  tail -30 "${log}"
}

# ordered by name: a union all without order by can come back in any order
COUNTS_SQL="set nocount on;
select t, n from (
select 'dim_date' as t, count(*) as n from core.dim_date
union all select 'dim_country', count(*) from core.dim_country
union all select 'dim_product', count(*) from core.dim_product
union all select 'dim_customer', count(*) from core.dim_customer
union all select 'fact_sales', count(*) from core.fact_sales
union all select 'fact_cancellations', count(*) from core.fact_cancellations
union all select 'churn_predictions', count(*) from ml.churn_predictions
union all select 'customer_segments', count(*) from ml.customer_segments
union all select 'revenue_x10000', cast(sum(revenue) * 10000 as bigint) from core.fact_sales
) as counts
order by t;"

run_all first
sql -d "${DB}" -Q "${COUNTS_SQL}" > "${OUT_DIR}/counts_first.txt"
run_all second
sql -d "${DB}" -Q "${COUNTS_SQL}" > "${OUT_DIR}/counts_second.txt"

echo "== idempotency: row counts after run 1 vs run 2"
cat "${OUT_DIR}/counts_first.txt"
if ! diff "${OUT_DIR}/counts_first.txt" "${OUT_DIR}/counts_second.txt"; then
  echo "::error title=idempotency::row counts changed on the second run" >&2
  exit 1
fi

echo "== trigger: allowed and blocked status changes"
sql -d "${DB}" -Q "set nocount on;
declare @c int = (select top 1 customer_id from ml.churn_predictions order by churn_probability desc);
insert into ml.retention_actions (customer_id, cutoff_date, action_type, reason, proposed_by)
values (@c, '2011-09-10', N'call', N'ci test', N'ci');
update ml.retention_actions set [status] = N'approved', decided_by = N'ci', decided_at = sysutcdatetime()
where reason = N'ci test';" >/dev/null

if sql -d "${DB}" -Q "update ml.retention_actions set [status] = N'proposed' where reason = N'ci test';" >/dev/null 2>&1; then
  echo "::error title=trigger::approved -> proposed was allowed but should be blocked" >&2
  exit 1
fi
if sql -d "${DB}" -Q "insert into ml.retention_actions (customer_id, cutoff_date, action_type, [status], proposed_by)
values (-1, '2011-09-10', N'email', N'approved', N'ci');" >/dev/null 2>&1; then
  echo "::error title=trigger::a new action starting as approved was allowed" >&2
  exit 1
fi
AUDIT_ROWS=$(sql -d "${DB}" -h -1 -Q "set nocount on; select count(*) from ml.retention_action_audit a
  join ml.retention_actions r on r.action_id = a.action_id where r.reason = N'ci test';" | tr -d '[:space:]')
if [[ "${AUDIT_ROWS}" != "2" ]]; then
  echo "::error title=trigger::expected 2 audit rows (proposed, approved), found ${AUDIT_ROWS}" >&2
  exit 1
fi
echo "trigger ok: 2 audit rows, bad changes blocked"

echo "== results"
sql -d "${DB}" -Q "set nocount on;
select check_name, severity, expected, actual, passed from dq.check_results
where run_id = (select top 1 run_id from dq.check_results order by run_at desc, result_id desc)
order by severity, check_name;" | tee "${OUT_DIR}/dq_results.txt"
sql -d "${DB}" -Q "set nocount on; select metric, value from rpt.vw_reconciliation;" | tee "${OUT_DIR}/reconciliation.txt"
sql -d "${DB}" -Q "set nocount on; select * from rpt.vw_risk_band_summary order by min_probability;" | tee "${OUT_DIR}/risk_bands.txt"
sql -d "${DB}" -Q "set nocount on; select * from rpt.vw_segment_summary order by actual_churn_rate;" | tee "${OUT_DIR}/segments.txt"
sql -d "${DB}" -Q "set nocount on; select year_month, revenue, cancelled_value, net_revenue, orders, customers, mom_growth_pct, yoy_growth_pct, is_complete_month from rpt.vw_monthly_sales order by month_start;" | tee "${OUT_DIR}/monthly.txt"
sql -d "${DB}" -Q "set nocount on; select top 5 country_name, revenue, revenue_share_pct, revenue_rank from rpt.vw_country_sales order by revenue_rank;" | tee "${OUT_DIR}/countries.txt"
sql -d "${DB}" -Q "set nocount on; select top 6 stock_code, description, revenue, net_revenue, revenue_rank, net_revenue_rank from rpt.vw_product_sales order by revenue_rank;" | tee "${OUT_DIR}/products.txt"
sql -d "${DB}" -Q "set nocount on; select top 3 customer_id, churn_probability, risk_band, segment, home_country, orders_before_cutoff, days_since_last_purchase from rpt.vw_customer_risk order by churn_probability desc;" | tee "${OUT_DIR}/customer_risk.txt"

echo "== all sql server checks passed"
