# Power BI model: spec and build guide

How to build the InsightOS report in Power BI Desktop on top of the SQL Server
database from `sql/run_all.sql`. The measures are in [measures.md](measures.md).

The `.pbix` file is built by hand in Power BI Desktop. Nothing here has been
run in Power BI yet. The SQL side is tested on SQL Server 2022 in GitHub Actions
(`.github/workflows/sql-server.yml`): every row count and total below comes from that run.

## 1. Load the database first

1. Export the data: `python -m insightos.export_sql` (writes `data/export/`).
2. Copy `data/export/` somewhere the SQL Server service can read, such as `C:\InsightOS\data\export\`.
   The service account often cannot read your user folders, which shows up as "Operating system error 5" on `BULK INSERT`.
3. In SSMS, open `sql/run_all.sql`, tick **Query > SQLCMD Mode**, remove the `--` in front of the two `:setvar` lines, set your folder, and press F5.
4. The last result grid is `dq.usp_run_checks`. Every `error` row must show `passed = 1`; the procedure throws if any do not.

## 2. Get the data

**Get Data > SQL Server**, server `localhost` (or `.\SQLEXPRESS`), database `InsightOS`, **Import** mode.
Select these objects and rename them in Power Query:

| Source object | Name in Power BI | Rows | Purpose |
| --- | --- | --- | --- |
| `core.fact_sales` | Sales | 1,003,434 | One row per sales line |
| `core.fact_cancellations` | Cancellations | 19,104 | Cancelled lines |
| `core.dim_date` | Date | 1,461 | Calendar, 2009 to 2012 |
| `core.dim_customer` | Customer | 5,929 | 5,928 customers (5,852 with sales, the rest with only cancellations), plus -1 = unknown |
| `core.dim_product` | Product | 4,927 | Products sold or cancelled (4,902 with sales) |
| `core.dim_country` | Country | 43 | Countries |
| `rpt.vw_customer_risk` | Customer Risk | 5,256 | Latest churn score, segment and history per customer |
| `rpt.vw_reconciliation` | SQL Control Totals | 13 | SQL's totals, for the data check page |

In Power Query, remove `sales_line_id` and `cancellation_line_id` (they are row ids, not
analysis columns, and they make the file larger).

## 3. Relationships

Every relationship uses an integer key. Power BI compares text without case, and 170 pairs
of stock codes differ only by case (`15056BL` and `15056bl`). A relationship on the stock
code would fail with "duplicate values".

| From (many) | To (one) | Active | Cross filter | Why |
| --- | --- | --- | --- | --- |
| Sales[date_key] | Date[date_key] | Yes | Single | Sales by invoice date |
| Sales[customer_id] | Customer[customer_id] | Yes | Single | |
| Sales[product_key] | Product[product_key] | Yes | Single | |
| Sales[country_key] | Country[country_key] | Yes | Single | Country of the invoice |
| Cancellations[date_key] | Date[date_key] | Yes | Single | |
| Cancellations[customer_id] | Customer[customer_id] | Yes | Single | |
| Cancellations[product_key] | Product[product_key] | Yes | Single | |
| Cancellations[country_key] | Country[country_key] | Yes | Single | |
| Customer[first_purchase_date_key] | Date[date_key] | **No** | Single | Used only by `New Customers` through USERELATIONSHIP |
| Customer Risk[customer_id] | Customer[customer_id] | Yes | **Both**, one-to-one | A risk-band slicer then also filters Sales |

Why the first-purchase relationship is inactive: Date already filters Sales directly. If it also
filtered Customer, Date would reach Sales by two paths (Date > Sales and Date > Customer > Sales),
which is ambiguous, so Power BI allows only one of them to be active.

Delete any relationship Power BI creates on its own that is not in this table.

## 4. Model settings

- **Date table:** select Date, then **Mark as date table** on `Date[date]`. Time intelligence needs this.
- **Sort by column:** `Date[month_name]` by `Date[month]`, `Date[month_short]` by `Date[month]`,
  `Date[day_name]` by `Date[day_of_week]`.
- **Hide** every key column (`*_key`, `customer_id` on the fact tables) so report builders use the dimensions.
- **Formats:** revenue as currency (GBP, £, 0 decimals on visuals), probabilities as percentage with 1 decimal.
- Create an empty table named `_Measures` (Enter data, one blank column) and put every measure from
  [measures.md](measures.md) in it, in the folders listed there.

## 5. Report pages

| Page | Visuals |
| --- | --- |
| Overview | Cards: Revenue, Orders, Customers, Avg Order Value. Line: Revenue and Revenue LY by month. Column: Revenue YoY % by month. Slicer: Date[year]. |
| Products and countries | Table: Product description, Revenue, Product Revenue Rank (top 20 by rank). Card: Top 10 Products Share %. Map or bar: Revenue by Country with Country Revenue Rank. |
| Customer risk | Cards: Scored Customers, High Risk Customers, Actual Churn Rate. Bar: Scored Customers by risk band. Matrix: segment by risk band, values Scored Customers and Avg Churn Probability, conditional colour from Risk Colour. Table: top 50 customers by churn probability. |
| Data check | Table: one row per check from section 6, with Python, SQL and Power BI values and Check Status. |

**Gross or net.** `Revenue` is gross: every sale as invoiced. 9,229 sales lines (£731,340) were
later reversed by an exact cancellation, and cancellations total £1.46M. Use `Net Revenue` when
the question is what the business kept; label which one each visual shows.

Keep `Customer[customer_id] = -1` (unknown) in mind: it carries 22.6% of sales lines, so
`Revenue` includes it but `Customers` does not count it.

## 6. Three-way reconciliation

Python, SQL Server and Power BI must agree before any screenshot goes in the README.
The Python values come from `reports/control_totals.json`. SQL Server checks them itself in
`dq.usp_run_checks` and fails the load if any differ. Power BI must then match both, with no
slicers applied.

| Check | Python | SQL (`rpt.vw_reconciliation`) | Power BI measure |
| --- | --- | --- | --- |
| Sales lines | 1,003,434 | sales_rows | `Check Sales Rows` |
| Revenue (£) | 19,645,617.807 | sales_revenue | `Check Revenue` |
| Units | 11,188,141 | sales_quantity | `Check Units` |
| Invoices | 39,516 | sales_invoices | `Check Orders` |
| Known customers | 5,852 | sales_customers | `Check Customers` |
| Products sold | 4,902 | sales_products | `Check Products` |
| Cancelled lines | 19,104 | cancellation_rows | `Check Cancellation Rows` |
| Scored customers | 5,256 | prediction_rows | `Check Scored Customers` |
| High-risk customers | 3,265 | prediction_high_risk | `Check High Risk` |

`Check Status` in [measures.md](measures.md) compares each Power BI value with the SQL table and shows OK or MISMATCH.

**Products: 4,902, not 4,903.** One stock code appears both as `47503J` and `47503J ` (trailing
space). SQL Server treats trailing spaces as insignificant, so the export strips them and all
three tools count the two as one product. Python's raw cleaning output still shows 4,903 distinct
codes; the control totals use the stripped codes.

## 7. When the report is built

1. Clear every slicer, open the Data check page, and confirm that all nine checked rows show OK.
2. Leave December 2011 out of any month-on-month comparison: it has only 9 days of data.
3. Save the file as `powerbi/InsightOS.pbix`. GitHub refuses files over 100 MB.
4. Take one screenshot per page and save them in `docs/powerbi/screenshots/` as `overview.png`,
   `products-countries.png`, `customer-risk.png` and `data-check.png`.
5. Update the places that still say it is not built: README (status, diagram, next steps),
   `docs/module3-sql-powerbi.md`, `docs/roles/data-analyst.md`, `measures.md` and this file.
