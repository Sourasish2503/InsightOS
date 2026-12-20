-- =====================================================================
-- 08) run the load and the data-quality checks
-- =====================================================================
exec core.usp_load_core;
go
exec ml.usp_load_ml @model_version = N'v1';
go
exec dq.usp_run_checks;
go
