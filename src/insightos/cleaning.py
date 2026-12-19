"""Cleaning rules for the UCI Online Retail II data.

Every input row ends up in exactly one bucket, so the counts always add up:

1. exact duplicate of an earlier row        -> dropped (counted)
2. invoice starts with "C"                   -> cancellations
3. stock code is a fee / admin line          -> excluded ("non_product")
4. quantity <= 0 or price <= 0               -> excluded ("bad_quantity_or_price")
5. everything else                           -> sales

Rows with no Customer ID stay in sales (they are real revenue) but customer
models must filter them out. See docs/data-contract.md.

CLI:
    python -m insightos.cleaning --input data/raw/online_retail_II.xlsx
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

RENAME = {
    "Invoice": "invoice",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "Price": "price",
    "Customer ID": "customer_id",
    "Country": "country",
}

# Fee and admin lines, checked against their descriptions in the real data
# (postage, manual entry, discount, samples, carriage, bank charges, adjustments,
# marketplace fees, commissions, test products). "PADS" is a real product and is
# deliberately NOT listed.
NON_PRODUCT_CODES = frozenset(
    {
        "POST", "DOT", "M", "D", "S", "B", "C2", "BANK CHARGES",
        "ADJUST", "ADJUST2", "AMAZONFEE", "CRUK", "TEST001", "TEST002",
    }
)


@dataclass
class CleanResult:
    sales: pd.DataFrame
    cancellations: pd.DataFrame
    excluded: pd.DataFrame
    report: dict


def load_raw(path: str | Path) -> pd.DataFrame:
    """Read the raw data (.xlsx with both sheets, or a folder of parquet parts)."""
    p = Path(path)
    if p.is_dir():
        files = sorted(p.glob("*.parquet"))
        if not files:
            raise FileNotFoundError(f"no .parquet files in {p}")
        df = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    elif p.suffix.lower() == ".xlsx":
        df = pd.concat(pd.read_excel(p, sheet_name=None).values(), ignore_index=True)
    else:
        raise ValueError(f"unsupported input: {p}")

    missing = set(RENAME) - set(df.columns)
    if missing:
        raise ValueError(f"missing expected columns: {sorted(missing)}")
    df = df.rename(columns=RENAME)[list(RENAME.values())]
    for col in ("invoice", "stock_code", "description"):
        df[col] = df[col].astype("string")
    return df


def clean(df: pd.DataFrame) -> CleanResult:
    """Apply the cleaning rules to a frame with the renamed columns."""
    rows_in = len(df)

    duplicated = df.duplicated(keep="first")
    n_duplicates = int(duplicated.sum())
    df = df.loc[~duplicated].copy()

    is_cancel = (
        df["invoice"].astype("string").str.startswith("C").fillna(False).to_numpy(dtype=bool)
    )
    non_product = (
        df["stock_code"].astype("string").str.upper().isin(NON_PRODUCT_CODES).to_numpy(dtype=bool)
    )
    bad_qty_price = ((df["quantity"] <= 0) | (df["price"] <= 0)).to_numpy(dtype=bool)

    bucket = np.select(
        [is_cancel, non_product, bad_qty_price],
        ["cancellation", "non_product", "bad_quantity_or_price"],
        default="sale",
    )

    sales = df.loc[bucket == "sale"].copy()
    sales["customer_id"] = sales["customer_id"].astype("Int64")
    sales["revenue"] = sales["quantity"] * sales["price"]
    cancellations = df.loc[bucket == "cancellation"].copy()
    cancellations["customer_id"] = cancellations["customer_id"].astype("Int64")
    excluded = df.loc[~np.isin(bucket, ["sale", "cancellation"])].copy()
    excluded["reason"] = bucket[~np.isin(bucket, ["sale", "cancellation"])]

    report = {
        "rows_in": rows_in,
        "exact_duplicates_removed": n_duplicates,
        "cancellation_rows": len(cancellations),
        "non_product_rows": int((bucket == "non_product").sum()),
        "bad_quantity_or_price_rows": int((bucket == "bad_quantity_or_price").sum()),
        "sales_rows": len(sales),
        "sales_rows_without_customer_id": int(sales["customer_id"].isna().sum()),
        "sales_customers": int(sales["customer_id"].nunique()),
        "sales_invoices": int(sales["invoice"].nunique()),
        "first_sale": str(sales["invoice_date"].min()),
        "last_sale": str(sales["invoice_date"].max()),
    }
    accounted = (
        report["exact_duplicates_removed"]
        + report["cancellation_rows"]
        + report["non_product_rows"]
        + report["bad_quantity_or_price_rows"]
        + report["sales_rows"]
    )
    if accounted != rows_in:
        raise ValueError(f"row accounting failed: {accounted} != {rows_in}")
    return CleanResult(sales, cancellations, excluded, report)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True, help=".xlsx file or folder of parquet parts")
    ap.add_argument("--out-dir", default="data/processed")
    ap.add_argument("--report", default="reports/cleaning_report.json")
    args = ap.parse_args(argv)

    result = clean(load_raw(args.input))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result.sales.to_parquet(out / "sales.parquet", index=False)
    result.cancellations.to_parquet(out / "cancellations.parquet", index=False)
    result.excluded.to_parquet(out / "excluded.parquet", index=False)

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result.report, indent=2) + "\n")
    print(json.dumps(result.report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
