# Data contract

Rules the whole project follows. Numbers below were measured on the real file
(1,067,371 raw rows). The same counts are written by the cleaning module to
`reports/cleaning_report.json`.

## Source

UCI Online Retail II: transactions of a UK online retailer, 2009-12-01 to 2011-12-09.
One Excel workbook with two sheets (525,461 rows for 2009-2010 and 541,910 rows for
2010-2011), combined into one table.

## Columns (verified)

| Raw column | Cleaned name | Meaning |
|---|---|---|
| Invoice | invoice | Invoice number. A leading `C` marks a cancellation. Six invoices start with `A` (bad-debt adjustments). |
| StockCode | stock_code | Product code, or a fee/admin code (see below) |
| Description | description | Product description (4,382 missing) |
| Quantity | quantity | Units on the line |
| InvoiceDate | invoice_date | Timestamp of the invoice |
| Price | price | Unit price |
| Customer ID | customer_id | Customer identifier. 22.8% of raw rows have none. |
| Country | country | Customer country (43 countries, 92% United Kingdom) |

## Cleaning rules

Every raw row goes into exactly one bucket, and the counts must add up to the input.

| Bucket | Rule | Rows |
|---|---|---|
| Exact duplicates | identical to an earlier row; the first is kept | 34,335 |
| Cancellations | invoice starts with `C`; kept separately, not deleted | 19,104 |
| Non-product lines | postage, manual, discount, samples, carriage, bank charges, adjustments, marketplace fees, commissions, test products | 4,511 |
| Bad quantity or price | quantity <= 0 or price <= 0 (stock write-offs, bad-debt adjustments) | 5,987 |
| **Sales** | everything else | **1,003,434** |

Notes:

- Sales keep rows with no Customer ID (226,838 rows), because they are real revenue. Customer models must filter them out.
- `PADS` is a real product, not a fee line. Gift vouchers are kept as sales.
- Sales cover 5,852 customers and 39,516 invoices.

## Churn definition

- Pick a cutoff date.
- Features use only transactions **before** the cutoff.
- A customer is churned if they make **no purchase in the 90 days after** the cutoff.
- Train and test are split by customer, and any imputation or scaling is fitted on train only. This avoids leakage.

## Not in this dataset

No marketing spend and no customer demographics. Neither will be invented. Anything synthetic is labelled as such.
