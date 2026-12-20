-- =====================================================================
-- 06) reporting views (rpt schema)
-- read by power bi and by the assistant's read-only sql tool (module 6).
-- create or alter = safe to re-run.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 6.1) monthly sales with month-on-month and year-on-year growth
-- dec 2011 stops on the 9th, so is_complete_month flags partial months
-- ---------------------------------------------------------------------
create or alter view rpt.vw_monthly_sales
as
with monthly as (
    select
        d.month_start,
        d.year_month,
        d.[year],
        d.[month],
        sum(f.revenue)                  as revenue,
        sum(cast(f.quantity as bigint)) as units,
        count(distinct f.invoice)       as orders,
        count(distinct case when f.customer_id <> -1 then f.customer_id end) as customers
    from core.fact_sales as f
    join core.dim_date as d on d.date_key = f.date_key
    group by d.month_start, d.year_month, d.[year], d.[month]
),
cancelled as (
    select d.month_start, sum(c.cancelled_value) as cancelled_value
    from core.fact_cancellations as c
    join core.dim_date as d on d.date_key = c.date_key
    group by d.month_start
),
with_flags as (
    select
        m.*,
        isnull(c.cancelled_value, 0) as cancelled_value,
        -- a month is complete when the data runs past its last day
        -- (the data stops on 9 dec 2011, so december 2011 is partial)
        case when eomonth(m.month_start) <= (select max(cast(invoice_datetime as date)) from core.fact_sales)
             then 1 else 0 end as complete,
        lag(m.revenue, 1)  over (order by m.month_start) as prev_month,
        lag(m.revenue, 12) over (order by m.month_start) as same_month_ly
    from monthly as m
    left join cancelled as c on c.month_start = m.month_start
)
select
    month_start,
    year_month,
    [year],
    [month],
    revenue,                                  -- gross: every sale as invoiced
    cancelled_value,                          -- value of cancelled lines in the month
    revenue - cancelled_value as net_revenue,
    units,
    orders,
    customers,
    cast(revenue / nullif(orders, 0) as decimal(18, 2)) as avg_order_value,
    prev_month    as revenue_prev_month,
    same_month_ly as revenue_same_month_last_year,
    -- growth is left blank for a partial month: 9 days against a full month is not growth
    case when complete = 1 then
        cast(100.0 * (revenue - prev_month) / nullif(prev_month, 0) as decimal(9, 2)) end as mom_growth_pct,
    case when complete = 1 then
        cast(100.0 * (revenue - same_month_ly) / nullif(same_month_ly, 0) as decimal(9, 2)) end as yoy_growth_pct,
    cast(complete as bit) as is_complete_month
from with_flags;
go

-- ---------------------------------------------------------------------
-- 6.2) sales by country, with share of total and rank
-- ---------------------------------------------------------------------
create or alter view rpt.vw_country_sales
as
with by_country as (
    select
        c.country_name,
        c.is_uk,
        sum(f.revenue)            as revenue,
        count(distinct f.invoice) as orders,
        count(distinct case when f.customer_id <> -1 then f.customer_id end) as customers
    from core.fact_sales as f
    join core.dim_country as c on c.country_key = f.country_key
    group by c.country_name, c.is_uk
)
select
    country_name,
    is_uk,
    revenue,
    orders,
    customers,
    cast(100.0 * revenue / sum(revenue) over () as decimal(9, 4)) as revenue_share_pct,
    dense_rank() over (order by revenue desc) as revenue_rank
from by_country;
go

-- ---------------------------------------------------------------------
-- 6.3) sales by product, ranked by gross and by net revenue
-- (one order of 80,995 paper craft birdies was cancelled 12 minutes later:
-- it ranks 4th on gross revenue but not on net)
-- ---------------------------------------------------------------------
create or alter view rpt.vw_product_sales
as
with by_product as (
    select
        p.product_key,
        p.stock_code,
        p.description,
        sum(f.revenue)                  as revenue,
        sum(cast(f.quantity as bigint)) as units,
        count(distinct f.invoice)       as orders,
        count(distinct case when f.customer_id <> -1 then f.customer_id end) as customers
    from core.fact_sales as f
    join core.dim_product as p on p.product_key = f.product_key
    group by p.product_key, p.stock_code, p.description
),
cancelled as (
    select product_key, sum(cancelled_value) as cancelled_value
    from core.fact_cancellations
    group by product_key
)
select
    b.product_key,
    b.stock_code,
    b.description,
    b.revenue,
    isnull(c.cancelled_value, 0)             as cancelled_value,
    b.revenue - isnull(c.cancelled_value, 0) as net_revenue,
    b.units,
    b.orders,
    b.customers,
    rank() over (order by b.revenue desc) as revenue_rank,
    rank() over (order by b.revenue - isnull(c.cancelled_value, 0) desc) as net_revenue_rank,
    rank() over (order by b.units desc)   as units_rank
from by_product as b
left join cancelled as c on c.product_key = b.product_key;
go

-- ---------------------------------------------------------------------
-- 6.4) latest churn score per customer with segment and history
-- history is counted only BEFORE the cutoff, which is what the model saw.
-- churned_in_next_90_days is the real outcome: for checking the model,
-- not an input to any decision.
-- ---------------------------------------------------------------------
create or alter view rpt.vw_customer_risk
as
with latest as (
    select max(cutoff_date) as cutoff_date from ml.churn_predictions
),
history as (
    select
        p.customer_id,
        count(distinct f.invoice)      as orders_before_cutoff,
        sum(f.revenue)                 as revenue_before_cutoff,
        max(f.invoice_datetime)        as last_purchase_before_cutoff
    from ml.churn_predictions as p
    join latest as l on l.cutoff_date = p.cutoff_date
    join core.fact_sales as f
      on f.customer_id = p.customer_id
     and f.invoice_datetime < p.cutoff_date
    group by p.customer_id
)
select
    p.customer_id,
    p.cutoff_date,
    p.model_version,
    p.churn_probability,
    p.risk_band,
    p.predicted_churn,
    s.segment,
    c.country_name as home_country,
    h.orders_before_cutoff,
    h.revenue_before_cutoff,
    cast(h.last_purchase_before_cutoff as date) as last_purchase_date,
    datediff(day, h.last_purchase_before_cutoff, p.cutoff_date) as days_since_last_purchase,
    p.churned_actual as churned_in_next_90_days
from ml.churn_predictions as p
join latest as l on l.cutoff_date = p.cutoff_date
join core.dim_customer as dc on dc.customer_id = p.customer_id
left join core.dim_country as c on c.country_key = dc.home_country_key
left join ml.customer_segments as s
  on s.customer_id = p.customer_id and s.cutoff_date = p.cutoff_date
left join history as h on h.customer_id = p.customer_id;
go

-- ---------------------------------------------------------------------
-- 6.5) segment summary for the latest cutoff
-- ---------------------------------------------------------------------
create or alter view rpt.vw_segment_summary
as
select
    s.segment,
    count(*)                                         as customers,
    cast(avg(p.churn_probability) as decimal(6, 4))  as avg_churn_probability,
    sum(case when p.risk_band = N'High' then 1 else 0 end) as high_risk_customers,
    cast(avg(cast(p.churned_actual as decimal(6, 4))) as decimal(6, 4)) as actual_churn_rate
from ml.customer_segments as s
join ml.churn_predictions as p
  on p.customer_id = s.customer_id and p.cutoff_date = s.cutoff_date
where s.cutoff_date = (select max(cutoff_date) from ml.customer_segments)
group by s.segment;
go

-- ---------------------------------------------------------------------
-- 6.6) risk band summary: do the bands mean what they say?
-- ---------------------------------------------------------------------
create or alter view rpt.vw_risk_band_summary
as
select
    risk_band,
    count(*)                                         as customers,
    cast(min(churn_probability) as decimal(6, 4))    as min_probability,
    cast(max(churn_probability) as decimal(6, 4))    as max_probability,
    cast(avg(cast(churned_actual as decimal(6, 4))) as decimal(6, 4)) as actual_churn_rate
from ml.churn_predictions
where cutoff_date = (select max(cutoff_date) from ml.churn_predictions)
group by risk_band;
go

-- ---------------------------------------------------------------------
-- 6.7) control totals from sql (same metric names as python's
-- control_totals.csv). power bi's check page shows the same numbers.
-- ---------------------------------------------------------------------
create or alter view rpt.vw_reconciliation
as
with latest_pred as (
    select * from ml.churn_predictions
    where cutoff_date = (select max(cutoff_date) from ml.churn_predictions)
),
latest_seg as (
    select * from ml.customer_segments
    where cutoff_date = (select max(cutoff_date) from ml.customer_segments)
)
select N'sales_rows' as metric, cast(count(*) as decimal(19, 4)) as value from core.fact_sales
union all select N'sales_revenue', cast(sum(revenue) as decimal(19, 4)) from core.fact_sales
union all select N'sales_quantity', cast(sum(cast(quantity as bigint)) as decimal(19, 4)) from core.fact_sales
union all select N'sales_invoices', count(distinct invoice) from core.fact_sales
union all select N'sales_customers', count(distinct case when customer_id <> -1 then customer_id end) from core.fact_sales
union all select N'sales_rows_without_customer', sum(case when customer_id = -1 then 1 else 0 end) from core.fact_sales
union all select N'sales_products', count(distinct product_key) from core.fact_sales
union all select N'sales_countries', count(distinct country_key) from core.fact_sales
union all select N'cancellation_rows', count(*) from core.fact_cancellations
union all select N'prediction_rows', count(*) from latest_pred
union all select N'prediction_high_risk', sum(case when risk_band = N'High' then 1 else 0 end) from latest_pred
union all select N'prediction_actual_churned', sum(cast(churned_actual as int)) from latest_pred
union all select N'segment_rows', count(*) from latest_seg;
go
