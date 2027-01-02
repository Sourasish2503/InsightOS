# Power BI measures (DAX)

Put every measure in the `_Measures` table. Folder names are in brackets.
Table and column names follow [model-spec.md](model-spec.md).
These measures are used in [the report](../../powerbi/InsightOS.pbix). After any change, check
them against the targets in section 6 of the spec.

## Base measures [1 Sales]

```dax
Revenue = SUM ( Sales[revenue] )

Orders = DISTINCTCOUNT ( Sales[invoice] )

Units = SUM ( Sales[quantity] )

-- unknown customer (-1) is excluded from customer counts, kept in revenue
Customers =
CALCULATE (
    DISTINCTCOUNT ( Sales[customer_id] ),
    Customer[is_known] = TRUE ()
)

Avg Order Value = DIVIDE ( [Revenue], [Orders] )

Revenue per Customer =
DIVIDE (
    CALCULATE ( [Revenue], Customer[is_known] = TRUE () ),
    [Customers]
)

Last Sale Date = CALCULATE ( MAX ( Sales[invoice_datetime] ), REMOVEFILTERS () )
```

## Time intelligence [2 Time]

The data stops on 9 December 2011. A plain SAMEPERIODLASTYEAR would compare those 9 days
with the whole of December 2010. The LY measure first keeps only dates up to the last sale,
then shifts them back a year, so both sides cover the same days.

```dax
Revenue LY =
VAR LastSale = [Last Sale Date]
VAR DatesWithData =
    FILTER ( VALUES ( 'Date'[date] ), 'Date'[date] <= LastSale )
RETURN
    CALCULATE ( [Revenue], SAMEPERIODLASTYEAR ( DatesWithData ) )

Revenue YoY % = DIVIDE ( [Revenue] - [Revenue LY], [Revenue LY] )

Revenue YTD = TOTALYTD ( [Revenue], 'Date'[date] )

Revenue Prev Month = CALCULATE ( [Revenue], PREVIOUSMONTH ( 'Date'[date] ) )

Revenue MoM % = DIVIDE ( [Revenue] - [Revenue Prev Month], [Revenue Prev Month] )

-- first purchase date is an inactive relationship (see model-spec.md, section 3)
New Customers =
CALCULATE (
    COUNTROWS ( Customer ),
    USERELATIONSHIP ( Customer[first_purchase_date_key], 'Date'[date_key] ),
    Customer[is_known] = TRUE ()
)
```

## Rankings [3 Rank]

```dax
Product Revenue Rank =
IF (
    HASONEVALUE ( 'Product'[product_key] ),
    RANKX ( ALL ( 'Product' ), [Revenue], , DESC, DENSE )
)

Country Revenue Rank =
IF (
    HASONEVALUE ( Country[country_key] ),
    RANKX ( ALL ( Country ), [Revenue], , DESC, DENSE )
)

Top 10 Products Revenue =
CALCULATE ( [Revenue], TOPN ( 10, ALL ( 'Product' ), [Revenue], DESC ) )

Top 10 Products Share % =
DIVIDE ( [Top 10 Products Revenue], CALCULATE ( [Revenue], ALL ( 'Product' ) ) )
```

## Churn risk [4 Risk]

The band thresholds come from `models/metrics_v1.json` (`risk_bands`). If the model is
retrained, update the two numbers in `Risk Label`.

```dax
Scored Customers = COUNTROWS ( 'Customer Risk' )

High Risk Customers =
CALCULATE ( [Scored Customers], 'Customer Risk'[risk_band] = "High" )

Avg Churn Probability = AVERAGE ( 'Customer Risk'[churn_probability] )

-- what really happened in the 90 days after the cutoff
Actual Churn Rate =
DIVIDE (
    CALCULATE ( [Scored Customers], 'Customer Risk'[churned_in_next_90_days] = TRUE () ),
    [Scored Customers]
)

-- revenue these customers brought in before the cutoff
High Risk Customer Revenue =
CALCULATE (
    SUM ( 'Customer Risk'[revenue_before_cutoff] ),
    'Customer Risk'[risk_band] = "High"
)

-- band for any group (a segment, a country) from its average probability
Risk Label =
VAR p = [Avg Churn Probability]
RETURN
    SWITCH (
        TRUE (),
        ISBLANK ( p ), BLANK (),
        p >= 0.6451, "High",
        p >= 0.3226, "Medium",
        "Low"
    )

-- for conditional formatting: Format > Background colour > Field value
Risk Colour =
SWITCH (
    [Risk Label],
    "High", "#C0392B",
    "Medium", "#E67E22",
    "Low", "#27AE60"
)
```

## Cancellations and net revenue [5 Cancellations]

`Revenue` is gross: every sale as invoiced. Some orders were cancelled soon after; the
largest, 80,995 paper craft birdies (£168,470), was cancelled 12 minutes later. Use
`Net Revenue` when the question is what the business kept.

```dax
Cancelled Value = SUM ( Cancellations[cancelled_value] )

Net Revenue = [Revenue] - [Cancelled Value]

Cancelled Lines = COUNTROWS ( Cancellations )

Cancelled Value % of Revenue = DIVIDE ( [Cancelled Value], [Revenue] )
```

## Data check [9 Check]

Each `Check` measure ignores every slicer and filter, so the data check page always shows
whole-database totals.

```dax
Check Sales Rows = CALCULATE ( COUNTROWS ( Sales ), REMOVEFILTERS () )
Check Revenue = CALCULATE ( [Revenue], REMOVEFILTERS () )
Check Units = CALCULATE ( [Units], REMOVEFILTERS () )
Check Orders = CALCULATE ( [Orders], REMOVEFILTERS () )
Check Customers = CALCULATE ( [Customers], REMOVEFILTERS () )
Check Products = CALCULATE ( DISTINCTCOUNT ( Sales[product_key] ), REMOVEFILTERS () )
Check Cancellation Rows = CALCULATE ( COUNTROWS ( Cancellations ), REMOVEFILTERS () )
Check Scored Customers = CALCULATE ( [Scored Customers], REMOVEFILTERS () )
Check High Risk = CALCULATE ( [High Risk Customers], REMOVEFILTERS () )

-- SQL's value for one metric, from rpt.vw_reconciliation
SQL Value =
CALCULATE (
    SUM ( 'SQL Control Totals'[value] ),
    'SQL Control Totals'[metric] = SELECTEDVALUE ( 'SQL Control Totals'[metric] )
)

-- Power BI's value for the metric on the current row of the check table
Power BI Value =
SWITCH (
    SELECTEDVALUE ( 'SQL Control Totals'[metric] ),
    "sales_rows", [Check Sales Rows],
    "sales_revenue", [Check Revenue],
    "sales_quantity", [Check Units],
    "sales_invoices", [Check Orders],
    "sales_customers", [Check Customers],
    "sales_products", [Check Products],
    "cancellation_rows", [Check Cancellation Rows],
    "prediction_rows", [Check Scored Customers],
    "prediction_high_risk", [Check High Risk]
)

Check Status =
VAR pbi = [Power BI Value]
VAR sqlv = [SQL Value]
RETURN
    SWITCH (
        TRUE (),
        ISBLANK ( pbi ), "not checked in Power BI",
        ROUND ( pbi, 2 ) = ROUND ( sqlv, 2 ), "OK",
        "MISMATCH"
    )
```

For the data check page: a table visual with `SQL Control Totals[metric]`, `SQL Value`,
`Power BI Value` and `Check Status`. Four metrics (`sales_rows_without_customer`,
`sales_countries`, `prediction_actual_churned`, `segment_rows`) show "not checked in Power BI"
on purpose; SQL already checks them against Python.

## Card labels

Text versions of five measures, so the cards always show British number formatting, whatever
the computer's regional settings. Use them only on cards: text cannot be summed or charted.

```dax
Revenue Card = "£" & FORMAT ( [Revenue], "#,0", "en-GB" )

Orders Card = FORMAT ( [Orders], "#,0", "en-GB" )

Customers Card = FORMAT ( [Customers], "#,0", "en-GB" )

Scored Card = FORMAT ( [Scored Customers], "#,0", "en-GB" )

High Risk Card = FORMAT ( [High Risk Customers], "#,0", "en-GB" )
```

## Which taught functions appear where

| Function | Measures |
| --- | --- |
| CALCULATE | Customers, Revenue LY, New Customers, every Check measure |
| Time intelligence | Revenue LY (SAMEPERIODLASTYEAR), Revenue YTD (TOTALYTD), Revenue Prev Month (PREVIOUSMONTH) |
| USERELATIONSHIP | New Customers |
| RANKX | Product Revenue Rank, Country Revenue Rank |
| TOPN | Top 10 Products Revenue |
| SWITCH | Risk Label, Risk Colour, Power BI Value, Check Status |
