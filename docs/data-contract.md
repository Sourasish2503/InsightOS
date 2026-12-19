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
- Customers are included only if they bought before the cutoff, and sales without a Customer ID are ignored.
- Five snapshots are built, 90 days apart. The latest (cutoff 2011-09-10) is the held-out test set, and the four earlier ones are for training. This is a split by time, so training never sees the test period. Imputation and scaling are fitted on training data only.
- `avg_days_between_orders` is empty for one-order customers. It is imputed later, on training data only.

Measured churn rate per snapshot: 42.5%, 69.8%, 64.8%, 67.7% and 56.5% (latest). It moves with the season: the latest window covers the pre-Christmas peak and the 2010-12-14 window covers the post-Christmas lull. Because the rate is high and changes between periods, the model report must also show a simple baseline (for example, "churned if no purchase in 90 days") so the model's gain is honest.

## Not in this dataset

No marketing spend and no customer demographics. Neither will be invented. Anything synthetic is labelled as such.
