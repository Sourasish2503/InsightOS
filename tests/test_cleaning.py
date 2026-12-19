import pandas as pd

from insightos.cleaning import clean

COLS = ["invoice", "stock_code", "description", "quantity", "invoice_date", "price", "customer_id", "country"]


def frame(rows):
    df = pd.DataFrame(rows, columns=COLS)
    df["invoice_date"] = pd.to_datetime(df["invoice_date"])
    return df


SALE = ["1001", "85048", "GLASS BALL", 12, "2010-01-04 10:00", 6.95, 13085.0, "United Kingdom"]


def test_every_row_lands_in_exactly_one_bucket():
    df = frame(
        [
            SALE,
            SALE,  # exact duplicate
            ["C1002", "85048", "GLASS BALL", -2, "2010-01-05 09:00", 6.95, 13085.0, "United Kingdom"],
            ["1003", "POST", "POSTAGE", 1, "2010-01-06 09:00", 18.0, 13085.0, "United Kingdom"],
            ["1004", "22423", "CAKESTAND", 0, "2010-01-07 09:00", 12.5, 13085.0, "United Kingdom"],
            ["1005", "22424", "CAKESTAND", 1, "2010-01-07 09:00", 0.0, 13085.0, "United Kingdom"],
            ["1006", "22425", "TEAPOT", 3, "2010-01-08 09:00", 4.0, None, "France"],
        ]
    )
    r = clean(df).report
    assert r["rows_in"] == 7
    assert r["exact_duplicates_removed"] == 1
    assert r["cancellation_rows"] == 1
    assert r["non_product_rows"] == 1
    assert r["bad_quantity_or_price_rows"] == 2
    assert r["sales_rows"] == 2


def test_missing_customer_id_is_kept_as_sale():
    df = frame([SALE, ["1006", "22425", "TEAPOT", 3, "2010-01-08 09:00", 4.0, None, "France"]])
    res = clean(df)
    assert len(res.sales) == 2
    assert res.report["sales_rows_without_customer_id"] == 1
    assert res.report["sales_customers"] == 1
    assert str(res.sales["customer_id"].dtype) == "Int64"


def test_revenue_and_case_insensitive_fee_codes():
    df = frame(
        [
            SALE,
            ["1007", "m", "Manual", 1, "2010-01-09 09:00", 50.0, 13085.0, "United Kingdom"],
            ["1008", "PADS", "PADS TO MATCH ALL CUSHIONS", 1, "2010-01-09 09:00", 0.001, 13085.0, "United Kingdom"],
        ]
    )
    res = clean(df)
    assert res.report["non_product_rows"] == 1  # lowercase "m" is a fee line
    assert set(res.sales["stock_code"]) == {"85048", "PADS"}  # PADS is a real product
    assert res.sales.loc[res.sales["stock_code"] == "85048", "revenue"].iloc[0] == 12 * 6.95
