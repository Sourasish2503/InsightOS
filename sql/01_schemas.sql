-- =====================================================================
-- 01) schemas (safe to re-run)
--   stg  = raw text exactly as exported from python, reloaded every run
--   core = cleaned star schema (dimensions + facts)
--   ml   = model outputs and retention actions
--   rpt  = reporting views for power bi and the assistant
--   dq   = data-quality results
-- =====================================================================
if schema_id(N'stg')  is null exec (N'create schema stg');
if schema_id(N'core') is null exec (N'create schema core');
if schema_id(N'ml')   is null exec (N'create schema ml');
if schema_id(N'rpt')  is null exec (N'create schema rpt');
if schema_id(N'dq')   is null exec (N'create schema dq');
go
