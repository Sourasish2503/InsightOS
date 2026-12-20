-- =====================================================================
-- 02) staging tables
-- every column is text: bad values are caught by try_convert in the
-- core load instead of failing the bulk insert halfway through.
-- staging is disposable, so drop and recreate is fine here.
-- stock_code is case-sensitive (collate ..._CS_AS): 170 pairs of codes differ
-- only by case (15056BL vs 15056bl) and are separate products in the data.
-- =====================================================================
drop table if exists stg.sales_lines;
create table stg.sales_lines (
    invoice      nvarchar(20)  null,
    stock_code   nvarchar(20)  collate Latin1_General_100_CS_AS null,
    description  nvarchar(200) null,
    quantity     nvarchar(20)  null,
    invoice_date nvarchar(30)  null,
    price        nvarchar(30)  null,
    customer_id  nvarchar(20)  null,
    country      nvarchar(60)  null
);

drop table if exists stg.cancellation_lines;
create table stg.cancellation_lines (
    invoice      nvarchar(20)  null,
    stock_code   nvarchar(20)  collate Latin1_General_100_CS_AS null,
    description  nvarchar(200) null,
    quantity     nvarchar(20)  null,
    invoice_date nvarchar(30)  null,
    price        nvarchar(30)  null,
    customer_id  nvarchar(20)  null,
    country      nvarchar(60)  null
);

drop table if exists stg.churn_predictions;
create table stg.churn_predictions (
    customer_id       nvarchar(20) null,
    cutoff            nvarchar(20) null,
    churn_probability nvarchar(30) null,
    predicted_churn   nvarchar(5)  null,
    risk_band         nvarchar(20) null,
    churned           nvarchar(5)  null
);

drop table if exists stg.segments;
create table stg.segments (
    customer_id nvarchar(20) null,
    cutoff      nvarchar(20) null,
    cluster     nvarchar(5)  null,
    segment     nvarchar(40) null
);

drop table if exists stg.control_totals;
create table stg.control_totals (
    metric nvarchar(60) null,
    value  nvarchar(40) null
);
go
