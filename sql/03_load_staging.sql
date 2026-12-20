-- =====================================================================
-- 03) load the csv files from python (python -m insightos.export_sql)
-- $(DataDir) must be a folder the sql server service can read, ending
-- with a slash, e.g. C:\InsightOS\data\export\ or /data/
-- format = 'csv' handles quoted descriptions such as: RECORD FRAME 7" SINGLE
-- datafiletype = 'widechar': the files are utf-16, which keeps the 78
-- descriptions with non-ascii characters intact on windows and linux alike
-- (codepage = '65001' would only work on windows).
-- rows end with crlf, and rowterminator = '\r\n' says so explicitly: the
-- default ('\n') means crlf on windows but lf on linux, where it left a stray
-- carriage return on the last column of every row.
-- =====================================================================
truncate table stg.sales_lines;
bulk insert stg.sales_lines
from '$(DataDir)sales.csv'
with (format = 'CSV', datafiletype = 'widechar', firstrow = 2,
      fieldquote = '"', fieldterminator = ',', rowterminator = '\r\n', tablock);

truncate table stg.cancellation_lines;
bulk insert stg.cancellation_lines
from '$(DataDir)cancellations.csv'
with (format = 'CSV', datafiletype = 'widechar', firstrow = 2,
      fieldquote = '"', fieldterminator = ',', rowterminator = '\r\n', tablock);

truncate table stg.churn_predictions;
bulk insert stg.churn_predictions
from '$(DataDir)churn_predictions.csv'
with (format = 'CSV', datafiletype = 'widechar', firstrow = 2,
      fieldquote = '"', fieldterminator = ',', rowterminator = '\r\n', tablock);

truncate table stg.segments;
bulk insert stg.segments
from '$(DataDir)segments.csv'
with (format = 'CSV', datafiletype = 'widechar', firstrow = 2,
      fieldquote = '"', fieldterminator = ',', rowterminator = '\r\n', tablock);

truncate table stg.control_totals;
bulk insert stg.control_totals
from '$(DataDir)control_totals.csv'
with (format = 'CSV', datafiletype = 'widechar', firstrow = 2,
      fieldquote = '"', fieldterminator = ',', rowterminator = '\r\n', tablock);
go

-- quick look at what arrived
select 'stg.sales_lines' as table_name, count(*) as row_count from stg.sales_lines
union all select 'stg.cancellation_lines', count(*) from stg.cancellation_lines
union all select 'stg.churn_predictions', count(*) from stg.churn_predictions
union all select 'stg.segments', count(*) from stg.segments
union all select 'stg.control_totals', count(*) from stg.control_totals;
go
