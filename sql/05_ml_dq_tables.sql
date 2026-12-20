-- =====================================================================
-- 05) model outputs, retention actions and data-quality results
-- created only if missing (safe to re-run)
-- =====================================================================

-- ---------------------------------------------------------------------
-- 5.1) churn predictions from module 2 (one row per customer per cutoff)
-- ---------------------------------------------------------------------
if object_id(N'ml.churn_predictions', N'U') is null
begin
    create table ml.churn_predictions (
        customer_id       int not null,
        cutoff_date       date not null,
        model_version     nvarchar(10) not null,
        churn_probability decimal(6, 4) not null,
        predicted_churn   bit not null,
        risk_band         nvarchar(10) not null,
        churned_actual    bit not null,   -- what really happened in the next 90 days
        loaded_at         datetime2(0) not null
            constraint df_churn_predictions_loaded default sysutcdatetime(),
        constraint pk_churn_predictions primary key (customer_id, cutoff_date, model_version),
        constraint fk_churn_predictions_customer foreign key (customer_id)
            references core.dim_customer (customer_id),
        constraint ck_churn_predictions_probability check (churn_probability between 0 and 1),
        constraint ck_churn_predictions_band check (risk_band in (N'Low', N'Medium', N'High'))
    );
end
go

-- ---------------------------------------------------------------------
-- 5.2) rfm segments from module 2
-- ---------------------------------------------------------------------
if object_id(N'ml.customer_segments', N'U') is null
begin
    create table ml.customer_segments (
        customer_id int not null,
        cutoff_date date not null,
        cluster_id  tinyint not null,
        segment     nvarchar(40) not null,
        constraint pk_customer_segments primary key (customer_id, cutoff_date),
        constraint fk_customer_segments_customer foreign key (customer_id)
            references core.dim_customer (customer_id)
    );
end
go

-- ---------------------------------------------------------------------
-- 5.3) retention actions: written by the assistant (module 6) only after
-- a human approves. operational data, so it is never truncated by a reload.
-- ---------------------------------------------------------------------
if object_id(N'ml.retention_actions', N'U') is null
begin
    create table ml.retention_actions (
        action_id   int identity(1, 1) not null,
        customer_id int not null,
        cutoff_date date not null,
        action_type nvarchar(30) not null,
        reason      nvarchar(400) null,
        [status]    nvarchar(10) not null
            constraint df_retention_actions_status default N'proposed',
        proposed_by nvarchar(60) not null,
        decided_by  nvarchar(60) null,
        created_at  datetime2(0) not null
            constraint df_retention_actions_created default sysutcdatetime(),
        decided_at  datetime2(0) null,
        constraint pk_retention_actions primary key (action_id),
        constraint fk_retention_actions_customer foreign key (customer_id)
            references core.dim_customer (customer_id),
        constraint ck_retention_actions_type
            check (action_type in (N'call', N'email', N'discount_offer', N'win_back_campaign')),
        constraint ck_retention_actions_status
            check ([status] in (N'proposed', N'approved', N'rejected', N'done'))
    );

    -- at most one open action of each type per customer
    create unique nonclustered index ux_retention_actions_open
        on ml.retention_actions (customer_id, action_type)
        where [status] in (N'proposed', N'approved');
end
go

-- 5.4) audit of every status change, filled by a trigger (see 06)
if object_id(N'ml.retention_action_audit', N'U') is null
begin
    create table ml.retention_action_audit (
        audit_id   int identity(1, 1) not null,
        action_id  int not null,
        old_status nvarchar(10) null,
        new_status nvarchar(10) not null,
        changed_by nvarchar(128) not null,
        changed_at datetime2(0) not null,
        constraint pk_retention_action_audit primary key (audit_id)
    );
end
go

-- ---------------------------------------------------------------------
-- 5.5) data-quality results: one row per check per run
-- ---------------------------------------------------------------------
if object_id(N'dq.check_results', N'U') is null
begin
    create table dq.check_results (
        result_id  int identity(1, 1) not null,
        run_id     uniqueidentifier not null,
        run_at     datetime2(0) not null,
        check_name nvarchar(100) not null,
        severity   nvarchar(10) not null,   -- error fails the run, warning does not
        expected   nvarchar(60) null,
        actual     nvarchar(60) null,
        passed     bit not null,
        constraint pk_check_results primary key (result_id),
        constraint ck_check_results_severity check (severity in (N'error', N'warning'))
    );
end
go
