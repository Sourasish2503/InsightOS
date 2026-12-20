-- =====================================================================
-- 07) procedures and trigger (create or alter = safe to re-run)
--   core.usp_load_core      staging -> dimensions and facts
--   ml.usp_load_ml          staging -> churn predictions and segments
--   ml.trg_retention_actions_status   audit + allowed status changes
--   dq.usp_run_checks       data-quality checks, fails loudly on errors
-- =====================================================================

-- ---------------------------------------------------------------------
-- 7.1) core.usp_load_core
-- all-or-nothing: one transaction, xact_abort on, so any error rolls back
-- everything. dimensions are upserted with merge (no duplicate keys on a
-- re-run); facts are rebuilt in full from staging.
-- ---------------------------------------------------------------------
create or alter procedure core.usp_load_core
as
begin
    set nocount on;
    set xact_abort on;

    -- 1) stop before touching anything if staging holds values that do not convert
    declare @bad_rows int, @msg nvarchar(400);

    -- a carriage return or line feed inside a value means the file's line
    -- endings were read wrongly: the text would load, but every name would differ
    with all_lines as (
        select quantity, price, invoice_date, customer_id, country, stock_code, invoice
        from stg.sales_lines
        union all
        select quantity, price, invoice_date, customer_id, country, stock_code, invoice
        from stg.cancellation_lines
    )
    select @bad_rows = count(*)
    from all_lines
    where try_convert(int, quantity) is null
       or try_convert(decimal(12, 4), price) is null
       or try_convert(datetime2(0), invoice_date, 120) is null
       or (customer_id is not null and try_convert(int, customer_id) is null)
       or country is null
       or stock_code is null
       or invoice is null
       -- checked column by column: stock_code has its own case-sensitive collation
       or charindex(nchar(13), country) > 0 or charindex(nchar(10), country) > 0
       or charindex(nchar(13), stock_code) > 0 or charindex(nchar(10), stock_code) > 0
       or charindex(nchar(13), invoice) > 0 or charindex(nchar(10), invoice) > 0;

    if @bad_rows > 0
    begin
        set @msg = concat(N'core.usp_load_core: ', @bad_rows,
                          N' staging rows have values that do not convert. nothing was loaded.');
        throw 50001, @msg, 1;
    end;

    begin transaction;

    -- 2) dim_date: every day of 2009-2012 (recursive cte), inserted once
    with days as (
        select cast('2009-01-01' as date) as d
        union all
        select dateadd(day, 1, d) from days where d < '2012-12-31'
    )
    insert into core.dim_date (date_key, [date], [year], [quarter], quarter_label, [month],
                               month_name, month_short, month_start, year_month, day_of_month,
                               day_of_week, day_name, is_weekend)
    select
        year(d) * 10000 + month(d) * 100 + day(d),
        d,
        year(d),
        datepart(quarter, d),
        concat(year(d), '-Q', datepart(quarter, d)),
        month(d),
        -- choose() instead of datename(): the same names whatever the server language
        choose(month(d), N'January', N'February', N'March', N'April', N'May', N'June', N'July',
               N'August', N'September', N'October', N'November', N'December'),
        choose(month(d), 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'),
        datefromparts(year(d), month(d), 1),
        format(d, 'yyyy-MM'),
        day(d),
        dw.day_of_week,
        choose(dw.day_of_week, N'Monday', N'Tuesday', N'Wednesday', N'Thursday', N'Friday',
               N'Saturday', N'Sunday'),
        case when dw.day_of_week in (6, 7) then 1 else 0 end
    from days
    -- 1900-01-01 was a monday, so this gives 1 = monday ... 7 = sunday
    cross apply (select datediff(day, '19000101', d) % 7 + 1 as day_of_week) as dw
    where not exists (select 1 from core.dim_date as x where x.[date] = days.d)
    option (maxrecursion 0);

    -- 3) dim_country
    with countries as (
        select distinct country from stg.sales_lines
        union
        select distinct country from stg.cancellation_lines
    )
    merge core.dim_country as t
    using (select country, case when country = N'United Kingdom' then 1 else 0 end as is_uk
           from countries) as s
       on t.country_name = s.country
    when not matched by target then
        insert (country_name, is_uk) values (s.country, s.is_uk);

    -- 4) dim_product: most frequent description per stock code (window function)
    with lines as (
        select stock_code, ltrim(rtrim(description)) as description from stg.sales_lines
        union all
        select stock_code, ltrim(rtrim(description)) from stg.cancellation_lines
    ),
    counted as (
        select stock_code, description, count(*) as uses
        from lines
        group by stock_code, description
    ),
    ranked as (
        select
            stock_code,
            description,
            count(*) over (partition by stock_code) as description_count,
            row_number() over (partition by stock_code
                               order by uses desc, description) as rn
        from counted
    )
    merge core.dim_product as t
    using (select stock_code, description, description_count from ranked where rn = 1) as s
       on t.stock_code = s.stock_code
    when matched and (isnull(t.description, N'') <> isnull(s.description, N'')
                      or t.description_count <> s.description_count) then
        update set description = s.description, description_count = s.description_count
    when not matched by target then
        insert (stock_code, description, description_count)
        values (s.stock_code, s.description, s.description_count);

    -- 5) dim_customer: -1 = unknown, then one row per customer id
    if not exists (select 1 from core.dim_customer where customer_id = -1)
        insert into core.dim_customer (customer_id, is_known) values (-1, 0);

    with lines as (
        select try_convert(int, customer_id) as customer_id, country,
               try_convert(datetime2(0), invoice_date, 120) as invoice_at, 1 as is_sale
        from stg.sales_lines
        where customer_id is not null
        union all
        select try_convert(int, customer_id), country,
               try_convert(datetime2(0), invoice_date, 120), 0
        from stg.cancellation_lines
        where customer_id is not null
    ),
    home_country as (
        -- most frequent country; ties go to the most recent, then alphabetical
        select customer_id, country,
               row_number() over (partition by customer_id
                                  order by count(*) desc, max(invoice_at) desc, country) as rn
        from lines
        group by customer_id, country
    ),
    dates as (
        -- purchase dates come from sales only, never from cancellations
        select customer_id,
               cast(min(case when is_sale = 1 then invoice_at end) as date) as first_purchase,
               cast(max(case when is_sale = 1 then invoice_at end) as date) as last_purchase
        from lines
        group by customer_id
    ),
    src as (
        select d.customer_id,
               c.country_key as home_country_key,
               d.first_purchase,
               d.last_purchase,
               year(d.first_purchase) * 10000 + month(d.first_purchase) * 100
                   + day(d.first_purchase) as first_purchase_date_key
        from dates as d
        join home_country as h on h.customer_id = d.customer_id and h.rn = 1
        join core.dim_country as c on c.country_name = h.country
    )
    merge core.dim_customer as t
    using src as s
       on t.customer_id = s.customer_id
    when matched and (isnull(t.home_country_key, -1) <> isnull(s.home_country_key, -1)
                      or isnull(t.first_purchase_date, '19000101') <> isnull(s.first_purchase, '19000101')
                      or isnull(t.last_purchase_date, '19000101') <> isnull(s.last_purchase, '19000101')) then
        update set home_country_key        = s.home_country_key,
                   first_purchase_date     = s.first_purchase,
                   last_purchase_date      = s.last_purchase,
                   first_purchase_date_key = s.first_purchase_date_key
    when not matched by target then
        insert (customer_id, is_known, home_country_key, first_purchase_date,
                last_purchase_date, first_purchase_date_key)
        values (s.customer_id, 1, s.home_country_key, s.first_purchase,
                s.last_purchase, s.first_purchase_date_key);

    -- 6) facts: rebuilt in full. left joins on purpose: a missing key gives a
    -- null, the not null column rejects it, and the whole load rolls back,
    -- instead of an inner join silently dropping the row.
    truncate table core.fact_sales;

    insert into core.fact_sales (invoice, invoice_datetime, date_key, customer_id,
                                 product_key, country_key, quantity, unit_price)
    select
        l.invoice,
        x.invoice_at,
        d.date_key,
        isnull(try_convert(int, l.customer_id), -1),
        p.product_key,
        c.country_key,
        try_convert(int, l.quantity),
        try_convert(decimal(12, 4), l.price)
    from stg.sales_lines as l
    cross apply (select try_convert(datetime2(0), l.invoice_date, 120) as invoice_at) as x
    left join core.dim_date    as d on d.[date] = cast(x.invoice_at as date)
    left join core.dim_product as p on p.stock_code = l.stock_code
    left join core.dim_country as c on c.country_name = l.country;

    truncate table core.fact_cancellations;

    insert into core.fact_cancellations (invoice, invoice_datetime, date_key, customer_id,
                                         product_key, country_key, quantity, unit_price)
    select
        l.invoice,
        x.invoice_at,
        d.date_key,
        isnull(try_convert(int, l.customer_id), -1),
        p.product_key,
        c.country_key,
        try_convert(int, l.quantity),
        try_convert(decimal(12, 4), l.price)
    from stg.cancellation_lines as l
    cross apply (select try_convert(datetime2(0), l.invoice_date, 120) as invoice_at) as x
    left join core.dim_date    as d on d.[date] = cast(x.invoice_at as date)
    left join core.dim_product as p on p.stock_code = l.stock_code
    left join core.dim_country as c on c.country_name = l.country;

    commit transaction;

    select 'core.dim_date' as table_name, count(*) as row_count from core.dim_date
    union all select 'core.dim_country', count(*) from core.dim_country
    union all select 'core.dim_product', count(*) from core.dim_product
    union all select 'core.dim_customer', count(*) from core.dim_customer
    union all select 'core.fact_sales', count(*) from core.fact_sales
    union all select 'core.fact_cancellations', count(*) from core.fact_cancellations;
end;
go

-- ---------------------------------------------------------------------
-- 7.2) ml.usp_load_ml: replaces the rows for the cutoffs in staging
-- (delete then insert inside one transaction = re-runs never duplicate)
-- ---------------------------------------------------------------------
create or alter procedure ml.usp_load_ml
    @model_version nvarchar(10) = N'v1'
as
begin
    set nocount on;
    set xact_abort on;

    declare @bad_rows int, @msg nvarchar(400);

    select @bad_rows = count(*)
    from stg.churn_predictions
    where try_convert(int, customer_id) is null
       or try_convert(date, cutoff, 23) is null
       or try_convert(decimal(6, 4), churn_probability) is null
       or try_convert(bit, predicted_churn) is null
       or try_convert(bit, churned) is null
       or risk_band not in (N'Low', N'Medium', N'High');

    if @bad_rows > 0
    begin
        set @msg = concat(N'ml.usp_load_ml: ', @bad_rows, N' prediction rows do not convert. nothing was loaded.');
        throw 50002, @msg, 1;
    end;

    begin transaction;

    delete p
    from ml.churn_predictions as p
    where p.model_version = @model_version
      and p.cutoff_date in (select distinct try_convert(date, cutoff, 23) from stg.churn_predictions);

    insert into ml.churn_predictions (customer_id, cutoff_date, model_version, churn_probability,
                                      predicted_churn, risk_band, churned_actual)
    select
        try_convert(int, customer_id),
        try_convert(date, cutoff, 23),
        @model_version,
        try_convert(decimal(6, 4), churn_probability),
        try_convert(bit, predicted_churn),
        risk_band,
        try_convert(bit, churned)
    from stg.churn_predictions;

    delete s
    from ml.customer_segments as s
    where s.cutoff_date in (select distinct try_convert(date, cutoff, 23) from stg.segments);

    insert into ml.customer_segments (customer_id, cutoff_date, cluster_id, segment)
    select try_convert(int, customer_id), try_convert(date, cutoff, 23),
           try_convert(tinyint, cluster), segment
    from stg.segments;

    commit transaction;

    select 'ml.churn_predictions' as table_name, count(*) as row_count from ml.churn_predictions
    union all select 'ml.customer_segments', count(*) from ml.customer_segments;
end;
go

-- ---------------------------------------------------------------------
-- 7.3) trigger on retention actions
-- * new actions must start as 'proposed' (the assistant proposes, a person decides)
-- * allowed changes: proposed -> approved / rejected, approved -> done
-- * every insert and status change is written to the audit table
-- ---------------------------------------------------------------------
create or alter trigger ml.trg_retention_actions_status
on ml.retention_actions
after insert, update
as
begin
    set nocount on;

    if exists (
        select 1
        from inserted as i
        left join deleted as d on d.action_id = i.action_id
        where (d.action_id is null and i.[status] <> N'proposed')
           or (d.action_id is not null and d.[status] <> i.[status]
               and not (   (d.[status] = N'proposed' and i.[status] in (N'approved', N'rejected'))
                        or (d.[status] = N'approved' and i.[status] = N'done')))
    )
    begin
        throw 50020, N'retention action: status change not allowed (proposed -> approved/rejected, approved -> done).', 1;
    end;

    insert into ml.retention_action_audit (action_id, old_status, new_status, changed_by, changed_at)
    select i.action_id, d.[status], i.[status], suser_sname(), sysutcdatetime()
    from inserted as i
    left join deleted as d on d.action_id = i.action_id
    where d.action_id is null or d.[status] <> i.[status];
end;
go

-- ---------------------------------------------------------------------
-- 7.4) dq.usp_run_checks
-- writes one row per check to dq.check_results, then throws if any
-- check with severity 'error' failed, so a bad load cannot pass quietly.
-- ---------------------------------------------------------------------
create or alter procedure dq.usp_run_checks
as
begin
    set nocount on;

    declare @run_id uniqueidentifier = newid();
    declare @run_at datetime2(0) = sysutcdatetime();
    declare @results table (
        check_name nvarchar(100), severity nvarchar(10),
        expected nvarchar(60), actual nvarchar(60), passed bit
    );

    -- 1) row counts: staging -> facts (nothing dropped or duplicated)
    insert into @results
    select N'sales rows: staging = fact', N'error',
           (select count(*) from stg.sales_lines), (select count(*) from core.fact_sales),
           case when (select count(*) from stg.sales_lines) = (select count(*) from core.fact_sales)
                then 1 else 0 end;

    insert into @results
    select N'cancellation rows: staging = fact', N'error',
           (select count(*) from stg.cancellation_lines), (select count(*) from core.fact_cancellations),
           case when (select count(*) from stg.cancellation_lines) = (select count(*) from core.fact_cancellations)
                then 1 else 0 end;

    -- 2) python control totals = sql totals (the python vs sql reconciliation)
    insert into @results
    select concat(N'python = sql: ', t.metric), N'error',
           t.value, cast(r.value as nvarchar(60)),
           case when try_convert(decimal(19, 4), t.value) = r.value then 1 else 0 end
    from stg.control_totals as t
    left join rpt.vw_reconciliation as r on r.metric = t.metric;

    -- every sql metric must have a python value too
    insert into @results
    select concat(N'metric missing in python totals: ', r.metric), N'error', N'present', N'missing', 0
    from rpt.vw_reconciliation as r
    where not exists (select 1 from stg.control_totals as t where t.metric = r.metric);

    -- 3) the monthly view adds up to the fact table
    insert into @results
    select N'rpt.vw_monthly_sales revenue = fact revenue', N'error',
           cast(f.revenue as nvarchar(60)), cast(m.revenue as nvarchar(60)),
           case when f.revenue = m.revenue then 1 else 0 end
    from (select sum(revenue) as revenue from core.fact_sales) as f
    cross join (select sum(revenue) as revenue from rpt.vw_monthly_sales) as m;

    -- 4) risk bands do not overlap: max(low) < min(medium) and max(medium) < min(high)
    insert into @results
    select N'risk bands are ordered by probability', N'error', N'ordered',
           concat(b.low_max, N' < ', b.med_min, N'..', b.med_max, N' < ', b.high_min),
           case when b.low_max < b.med_min and b.med_max < b.high_min then 1 else 0 end
    from (
        select max(case when risk_band = N'Low'    then churn_probability end) as low_max,
               min(case when risk_band = N'Medium' then churn_probability end) as med_min,
               max(case when risk_band = N'Medium' then churn_probability end) as med_max,
               min(case when risk_band = N'High'   then churn_probability end) as high_min
        from ml.churn_predictions
        where cutoff_date = (select max(cutoff_date) from ml.churn_predictions)
    ) as b;

    -- 5) every scored customer has a segment for the same cutoff
    insert into @results
    select N'every prediction has a segment', N'error', N'0',
           cast(count(*) as nvarchar(60)), case when count(*) = 0 then 1 else 0 end
    from ml.churn_predictions as p
    where not exists (select 1 from ml.customer_segments as s
                      where s.customer_id = p.customer_id and s.cutoff_date = p.cutoff_date);

    -- 6) every scored customer bought before the cutoff (the model's own rule)
    insert into @results
    select N'scored customers bought before the cutoff', N'error', N'0',
           cast(count(*) as nvarchar(60)), case when count(*) = 0 then 1 else 0 end
    from ml.churn_predictions as p
    where not exists (select 1 from core.fact_sales as f
                      where f.customer_id = p.customer_id and f.invoice_datetime < p.cutoff_date);

    -- 7) warnings: known data issues, recorded so they stay visible
    insert into @results
    select N'cancellations with positive quantity', N'warning', N'0',
           cast(count(*) as nvarchar(60)), case when count(*) = 0 then 1 else 0 end
    from core.fact_cancellations
    where quantity > 0;

    insert into @results
    select N'stock codes that differ only by letter case', N'warning', N'0',
           cast(isnull(sum(codes), 0) as nvarchar(60)),
           case when isnull(sum(codes), 0) = 0 then 1 else 0 end
    from (
        select count(*) as codes
        from core.dim_product
        group by upper(stock_code)
        having count(*) > 1
    ) as collisions;

    -- sales lines that a later cancellation reverses exactly (same customer,
    -- product and quantity). they stay in gross revenue; net revenue removes them.
    insert into @results
    select N'sales lines reversed by a later cancellation (value)', N'warning', N'0',
           concat(count(*), N' lines, ', cast(isnull(sum(f.revenue), 0) as decimal(18, 2))),
           case when count(*) = 0 then 1 else 0 end
    from core.fact_sales as f
    where f.customer_id <> -1
      and exists (select 1 from core.fact_cancellations as c
                  where c.customer_id = f.customer_id
                    and c.product_key = f.product_key
                    and c.quantity = -f.quantity
                    and c.invoice_datetime >= f.invoice_datetime);

    insert into @results
    select N'share of sales lines without a customer id (%)', N'warning', N'informational',
           cast(cast(100.0 * sum(case when customer_id = -1 then 1 else 0 end) / count(*)
                     as decimal(5, 2)) as nvarchar(60)), 1
    from core.fact_sales;

    insert into dq.check_results (run_id, run_at, check_name, severity, expected, actual, passed)
    select @run_id, @run_at, check_name, severity, expected, actual, passed from @results;

    select check_name, severity, expected, actual, passed
    from @results
    order by passed, severity, check_name;

    declare @failed nvarchar(max) = (
        select string_agg(check_name, N'; ')
        from @results
        where severity = N'error' and passed = 0
    );

    if @failed is not null
    begin
        declare @msg nvarchar(2048) = left(concat(N'data-quality checks failed: ', @failed), 2048);
        throw 50010, @msg, 1;
    end;
end;
go
