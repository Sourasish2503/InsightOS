"""Export the processed data as CSV files for SQL Server, plus control totals.

SQL Server loads these with BULK INSERT (sql/03_load_staging.sql). The files go
to data/export/ (git-ignored):

    sales.csv               one row per clean sales line
    cancellations.csv       one row per cancelled line (invoice starts with C)
    churn_predictions.csv   latest-snapshot churn scores from Module 2
    segments.csv            RFM segments from Module 2
    control_totals.csv      totals computed here, checked again inside SQL Server

Control totals use exact decimal arithmetic (not floats), so SQL Server's
decimal sums must match them to the penny. This is the Python half of the
Python vs SQL vs Power BI reconciliation.

Every CSV is UTF-16 (with a byte-order mark), comma-separated, double-quoted
where needed, with a header row and CRLF (Windows) line endings. UTF-16 is what
BULK INSERT reads as `datafiletype = 'widechar'` on both Windows and Linux
SQL Server; the UTF-8 option (`codepage = '65001'`) is Windows-only.
Missing values are written as empty fields.

CLI:
    python -m insightos.export_sql
"""
from __future__ import annotations

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
CSV_ENCODING = "utf-16"  # read by sql server as datafiletype = 'widechar'

SALES_COLUMNS = [
    "invoice",
    "stock_code",
    "description",
    "quantity",
    "invoice_date",
    "price",
    "customer_id",
    "country",
]
PREDICTION_COLUMNS = [
    "customer_id",
    "cutoff",
    "churn_probability",
    "predicted_churn",
    "risk_band",
    "churned",
]
SEGMENT_COLUMNS = ["customer_id", "cutoff", "cluster", "segment"]


def exact_revenue(df: pd.DataFrame) -> Decimal:
    """Sum of quantity * price with exact decimals, as SQL Server computes it."""
    total = Decimal(0)
    for q, p in zip(df["quantity"].to_numpy(), df["price"].to_numpy()):
        total += Decimal(int(q)) * Decimal(repr(float(p)))
    return total


def control_totals(
    sales: pd.DataFrame,
    cancellations: pd.DataFrame,
    predictions: pd.DataFrame,
    segments: pd.DataFrame,
) -> list[dict]:
    """Totals that SQL Server must reproduce exactly."""
    rows = [
        ("sales_rows", len(sales)),
        ("sales_revenue", exact_revenue(sales)),
        ("sales_quantity", int(sales["quantity"].sum())),
        ("sales_invoices", sales["invoice"].nunique()),
        ("sales_customers", sales["customer_id"].dropna().nunique()),
        ("sales_rows_without_customer", int(sales["customer_id"].isna().sum())),
        ("sales_products", normalise_stock_code(sales["stock_code"]).nunique()),
        ("sales_countries", sales["country"].nunique()),
        ("cancellation_rows", len(cancellations)),
        ("prediction_rows", len(predictions)),
        ("prediction_high_risk", int((predictions["risk_band"] == "High").sum())),
        ("prediction_actual_churned", int(predictions["churned"].sum())),
        ("segment_rows", len(segments)),
    ]
    return [{"metric": m, "value": str(v)} for m, v in rows]


def normalise_stock_code(codes: pd.Series) -> pd.Series:
    """Strip trailing spaces from stock codes.

    SQL Server ignores trailing spaces when comparing text, so '47503J ' and
    '47503J' would collide on the product key. Case is kept as it is: SQL
    uses a case-sensitive collation for stock codes, so '15056BL' and
    '15056bl' stay two products, as they are in pandas.
    """
    return codes.str.rstrip()


def _prepare_lines(df: pd.DataFrame) -> pd.DataFrame:
    out = df[SALES_COLUMNS].copy()
    out["stock_code"] = normalise_stock_code(out["stock_code"])
    out["invoice_date"] = pd.to_datetime(out["invoice_date"]).dt.strftime(DATE_FORMAT)
    out["price"] = out["price"].map(lambda p: repr(float(p)))
    out["customer_id"] = out["customer_id"].astype("Int64")
    return out


def _prepare_ml(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    out = df[columns].copy()
    out["cutoff"] = pd.to_datetime(out["cutoff"]).dt.strftime("%Y-%m-%d")
    return out


def write_csv(df: pd.DataFrame, path: Path) -> None:
    df.to_csv(
        path,
        index=False,  # no unnamed index column on reload
        encoding=CSV_ENCODING,
        lineterminator="\r\n",
        quoting=csv.QUOTE_MINIMAL,
        na_rep="",
    )


def export(processed: Path, out_dir: Path) -> dict:
    sales = pd.read_parquet(processed / "sales.parquet")
    cancellations = pd.read_parquet(processed / "cancellations.parquet")
    predictions = pd.read_parquet(processed / "churn_predictions.parquet")
    segments = pd.read_parquet(processed / "segments.parquet")

    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(_prepare_lines(sales), out_dir / "sales.csv")
    write_csv(_prepare_lines(cancellations), out_dir / "cancellations.csv")
    write_csv(_prepare_ml(predictions, PREDICTION_COLUMNS), out_dir / "churn_predictions.csv")
    write_csv(_prepare_ml(segments, SEGMENT_COLUMNS), out_dir / "segments.csv")

    totals = control_totals(sales, cancellations, predictions, segments)
    write_csv(pd.DataFrame(totals), out_dir / "control_totals.csv")
    return {t["metric"]: t["value"] for t in totals}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--processed", default="data/processed")
    ap.add_argument("--out-dir", default="data/export")
    ap.add_argument("--report", default="reports/control_totals.json")
    args = ap.parse_args(argv)

    totals = export(Path(args.processed), Path(args.out_dir))
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(totals, indent=2) + "\n")
    print(json.dumps(totals, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
