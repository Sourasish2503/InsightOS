-- =====================================================================
-- InsightOS: build and load the whole database in one go.
-- safe to re-run: the second run gives the same row counts, no errors.
--
-- command line (sqlcmd):
--   sqlcmd -S localhost -E -C -i run_all.sql -v DatabaseName=InsightOS DataDir="C:\InsightOS\data\export\"
--   (run it from inside the sql folder, so the :r paths below resolve)
--
-- ssms:
--   1) Query > SQLCMD Mode (must be ticked, or :r and $(...) do nothing)
--   2) remove the -- in front of the two :setvar lines and set your folder
--   3) open this file from the sql folder and press F5
-- =====================================================================
-- :setvar DatabaseName InsightOS
-- :setvar DataDir C:\InsightOS\data\export\

:on error exit

:r 00_database.sql
:r 01_schemas.sql
:r 02_staging_tables.sql
:r 03_load_staging.sql
:r 04_core_tables.sql
:r 05_ml_dq_tables.sql
:r 06_views.sql
:r 07_procedures.sql
:r 08_run_load.sql
