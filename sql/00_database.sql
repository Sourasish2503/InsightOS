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
