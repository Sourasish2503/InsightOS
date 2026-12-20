-- =====================================================================
-- 00) create the database (safe to re-run)
-- =====================================================================
if db_id(N'$(DatabaseName)') is null
begin
    create database [$(DatabaseName)];
end
go

use [$(DatabaseName)];
go

-- sqlcmd starts with quoted_identifier off; ssms starts with it on. both must
-- be on for the indexed computed columns (fact revenue) and the filtered index
-- on retention actions, and procedures keep the setting they were created with.
set ansi_nulls on;
set quoted_identifier on;
go
