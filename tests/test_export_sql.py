import csv
import re
from decimal import Decimal
from pathlib import Path

import pandas as pd

from insightos.export_sql import (
    SALES_COLUMNS,
    _prepare_lines,
    control_totals,
    exact_revenue,
    normalise_stock_code,
    write_csv,
)


def sample_lines():
    return pd.DataFrame(
        {
            "invoice": ["489434", "489434", "489435"],
            "stock_code": ["22041", "47503J ", "15056bl"],
            "description": ['RECORD FRAME 7" SINGLE SIZE ', "BOX, LARGE", "CAFÉ SIGN"],
            "quantity": [48, 3, 1],
            "invoice_date": pd.to_datetime(["2009-12-01 07:45", "2009-12-01 07:45", "2009-12-02 10:00"]),
            "price": [2.1, 0.85, 0.001],
            "customer_id": pd.array([13085, None, 13085], dtype="Int64"),
            "country": ["United Kingdom", "United Kingdom", "France"],
            "revenue": [100.8, 2.55, 0.001],
        }
    )


def test_exact_revenue_has_no_float_error():
    df = pd.DataFrame({"quantity": [3, 10], "price": [0.1, 0.7]})
    # 3 * 0.1 + 10 * 0.7 = 7.3 exactly; float arithmetic gives 7.300000000000001
    assert exact_revenue(df) == Decimal("7.3")


def test_stock_codes_lose_trailing_spaces_but_keep_case():
    out = normalise_stock_code(pd.Series(["47503J ", "15056bl", "15056BL"]))
    assert out.tolist() == ["47503J", "15056bl", "15056BL"]


def test_csv_round_trip_keeps_quotes_commas_and_accents(tmp_path):
    path = tmp_path / "sales.csv"
    write_csv(_prepare_lines(sample_lines()), path)
    with open(path, newline="", encoding="utf-16") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == SALES_COLUMNS
    assert rows[1][2] == 'RECORD FRAME 7" SINGLE SIZE '
    assert rows[2][2] == "BOX, LARGE"
    assert rows[3][2] == "CAFÉ SIGN"
    assert rows[2][1] == "47503J"  # trailing space stripped
    assert rows[1][4] == "2009-12-01 07:45:00"  # style 120 for sql server


def test_missing_customer_is_an_empty_field_and_tiny_prices_stay_decimal(tmp_path):
    path = tmp_path / "sales.csv"
    write_csv(_prepare_lines(sample_lines()), path)
    rows = list(csv.reader(open(path, newline="", encoding="utf-16")))
    assert rows[2][6] == ""  # NULL in sql server, not "nan" or "<NA>"
    assert rows[3][5] == "0.001"  # never 1e-03, which sql server cannot convert
    assert "e" not in "".join(r[5] for r in rows[1:])


def test_no_index_column_in_export(tmp_path):
    path = tmp_path / "sales.csv"
    write_csv(_prepare_lines(sample_lines()), path)
    header = open(path, encoding="utf-16").readline().strip().split(",")
    assert "Unnamed: 0" not in header and header[0] == "invoice"


def test_control_totals_count_products_after_normalising():
    lines = sample_lines()
    lines.loc[3] = lines.loc[1]
    lines.loc[3, "stock_code"] = "47503J"  # twin of "47503J " once stripped
    preds = pd.DataFrame({"risk_band": ["High", "Low"], "churned": [1, 0]})
    segs = pd.DataFrame({"segment": ["Loyal", "Loyal"]})
    totals = {t["metric"]: t["value"] for t in control_totals(lines, lines.iloc[:0], preds, segs)}
    assert totals["sales_products"] == "3"
    assert totals["sales_rows_without_customer"] == "2"  # row 1 and its copy
    assert totals["prediction_high_risk"] == "1"
    assert totals["sales_customers"] == "1"


def test_files_are_utf16_with_crlf_for_bulk_insert(tmp_path):
    path = tmp_path / "sales.csv"
    write_csv(_prepare_lines(sample_lines()), path)
    raw = path.read_bytes()
    assert raw[:2] == b"\xff\xfe"  # utf-16 little-endian byte-order mark
    text = raw.decode("utf-16")
    # every line ends with crlf, matching rowterminator in sql/03_load_staging.sql
    assert "\r\n" in text and text.count("\n") == text.count("\r\n")
    # the load script spells that line ending as bytes, in all five loads
    script = (Path(__file__).parents[1] / "sql" / "03_load_staging.sql").read_text(encoding="utf-8")
    terminators = re.findall(r"rowterminator = '0x(\w+)', tablock", script)
    assert [bytes.fromhex(t) for t in terminators] == ["\r\n".encode("utf-16-le")] * 5
