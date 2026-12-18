# Data contract

Rules the whole project follows. Anything marked **to verify** is checked
against the real file in the cleaning module and corrected here if wrong.

## Source

UCI Online Retail II: transactions of a UK online retailer, Dec 2009 to Dec 2011.
One Excel workbook, two sheets (one per period), combined into one table.

## Expected columns (to verify)

| Column | Meaning |
|---|---|
| Invoice | Invoice number. A leading `C` marks a cancellation. |
| StockCode | Product code |
| Description | Product description |
| Quantity | Units on the line (negative on cancellations) |
| InvoiceDate | Timestamp of the invoice |
| Price | Unit price |
| Customer ID | Customer identifier. Some rows are missing it (to verify how many). |
| Country | Customer country |

## Cleaning rules (decided up front)

- Rows without a Customer ID are kept for revenue totals but excluded from customer models.
- Cancellations (`C` invoices) are separated from sales, not silently dropped.
- Non-positive prices and non-product stock codes are inspected before removal, and each removal is counted in the cleaning report.

## Churn definition

- Pick a cutoff date.
- Features use only transactions **before** the cutoff.
- A customer is churned if they make **no purchase in the 90 days after** the cutoff.
- Train and test are split by customer, and any imputation or scaling is fitted on train only. This avoids leakage.

## Not in this dataset

No marketing spend and no customer demographics. Neither will be invented. Anything synthetic is labelled as such.
