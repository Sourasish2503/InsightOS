-- =====================================================================
-- 04) star schema: dimensions and facts
-- created only if missing, so re-running never hits "already exists"
-- or primary key errors. data is refreshed by core.usp_load_core.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 4.1) dim_date: one row per calendar day, full years 2009-2012
-- power bi time intelligence needs complete, unbroken years
-- ---------------------------------------------------------------------
if object_id(N'core.dim_date', N'U') is null
begin
    create table core.dim_date (
        date_key       int          not null,  -- yyyymmdd, e.g. 20111209
        [date]         date         not null,
        [year]         smallint     not null,
        [quarter]      tinyint      not null,
        quarter_label  char(7)      not null,  -- 2011-Q4
        [month]        tinyint      not null,
        month_name     nvarchar(10) not null,
        month_short    char(3)      not null,
        month_start    date         not null,
        year_month     char(7)      not null,  -- 2011-12
        day_of_month   tinyint      not null,
        day_of_week    tinyint      not null,  -- 1 = monday
        day_name       nvarchar(10) not null,
        is_weekend     bit          not null,
        constraint pk_dim_date primary key (date_key),
        constraint uq_dim_date_date unique ([date])
    );
end
go

-- ---------------------------------------------------------------------
-- 4.2) dim_country
-- ---------------------------------------------------------------------
if object_id(N'core.dim_country', N'U') is null
begin
    create table core.dim_country (
        country_key  int identity(1, 1) not null,
        country_name nvarchar(60) not null,
        is_uk        bit not null,
        constraint pk_dim_country primary key (country_key),
        constraint uq_dim_country_name unique (country_name)
    );
end
go

-- ---------------------------------------------------------------------
-- 4.3) dim_product: one row per stock code
-- description = the most frequent text for that code (646 codes have more
-- than one spelling in the raw data)
-- stock_code is case-sensitive, so 15056BL and 15056bl stay two products.
-- power bi is case-insensitive, which is why every relationship uses the
-- integer product_key, never the stock code.
-- ---------------------------------------------------------------------
if object_id(N'core.dim_product', N'U') is null
begin
    create table core.dim_product (
        product_key        int identity(1, 1) not null,
        stock_code         nvarchar(20)  collate Latin1_General_100_CS_AS not null,
        description        nvarchar(200) null,
        description_count  int not null,  -- how many spellings the code had
        constraint pk_dim_product primary key (product_key),
        constraint uq_dim_product_code unique (stock_code)
    );
end
go

-- ---------------------------------------------------------------------
-- 4.4) dim_customer: one row per customer id, plus -1 = unknown
-- 22.6% of sales lines have no customer id; they point to -1 so every
-- fact row joins and power bi totals stay complete.
-- ---------------------------------------------------------------------
if object_id(N'core.dim_customer', N'U') is null
begin
    create table core.dim_customer (
        customer_id             int not null,
        is_known                bit not null,
        home_country_key        int null,   -- most frequent invoice country
        first_purchase_date     date null,
        last_purchase_date      date null,
        first_purchase_date_key int null,   -- for "new customers" in power bi
        constraint pk_dim_customer primary key (customer_id),
        constraint fk_dim_customer_country foreign key (home_country_key)
            references core.dim_country (country_key),
        constraint fk_dim_customer_first_date foreign key (first_purchase_date_key)
            references core.dim_date (date_key)
    );
end
go

-- ---------------------------------------------------------------------
-- 4.5) fact_sales: one row per clean sales line (grain = invoice line)
-- revenue is a computed column, so it always equals quantity * unit_price
-- ---------------------------------------------------------------------
if object_id(N'core.fact_sales', N'U') is null
begin
    create table core.fact_sales (
        sales_line_id    bigint identity(1, 1) not null,
        invoice          nvarchar(20) not null,
        invoice_datetime datetime2(0) not null,
        date_key         int not null,
        customer_id      int not null,
        product_key      int not null,
        country_key      int not null,
        quantity         int not null,
        unit_price       decimal(12, 4) not null,
        revenue          as cast(quantity * unit_price as decimal(18, 4)) persisted,
        constraint pk_fact_sales primary key (sales_line_id),
        constraint fk_fact_sales_date     foreign key (date_key)    references core.dim_date (date_key),
        constraint fk_fact_sales_customer foreign key (customer_id) references core.dim_customer (customer_id),
        constraint fk_fact_sales_product  foreign key (product_key) references core.dim_product (product_key),
        constraint fk_fact_sales_country  foreign key (country_key) references core.dim_country (country_key),
        constraint ck_fact_sales_quantity check (quantity > 0),
        constraint ck_fact_sales_price    check (unit_price > 0)
    );

    -- indexes for the common filters: by date, by customer, by product
    create nonclustered index ix_fact_sales_date
        on core.fact_sales (date_key) include (quantity, revenue, customer_id, invoice);
    create nonclustered index ix_fact_sales_customer
        on core.fact_sales (customer_id, invoice_datetime) include (revenue, invoice);
    create nonclustered index ix_fact_sales_product
        on core.fact_sales (product_key) include (quantity, revenue);
end
go

-- ---------------------------------------------------------------------
-- 4.6) fact_cancellations: cancelled lines (invoice starts with C)
-- kept separate from sales, never silently dropped (data contract)
-- ---------------------------------------------------------------------
if object_id(N'core.fact_cancellations', N'U') is null
begin
    create table core.fact_cancellations (
        cancellation_line_id bigint identity(1, 1) not null,
        invoice              nvarchar(20) not null,
        invoice_datetime     datetime2(0) not null,
        date_key             int not null,
        customer_id          int not null,
        product_key          int not null,
        country_key          int not null,
        quantity             int not null,   -- negative on cancellations
        unit_price           decimal(12, 4) not null,
        cancelled_value      as cast(-quantity * unit_price as decimal(18, 4)) persisted,
        constraint pk_fact_cancellations primary key (cancellation_line_id),
        constraint fk_fact_cancel_date     foreign key (date_key)    references core.dim_date (date_key),
        constraint fk_fact_cancel_customer foreign key (customer_id) references core.dim_customer (customer_id),
        constraint fk_fact_cancel_product  foreign key (product_key) references core.dim_product (product_key),
        constraint fk_fact_cancel_country  foreign key (country_key) references core.dim_country (country_key)
    );

    create nonclustered index ix_fact_cancellations_date
        on core.fact_cancellations (date_key) include (quantity, unit_price, customer_id);
end
go
