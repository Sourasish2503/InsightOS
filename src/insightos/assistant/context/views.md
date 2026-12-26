# Reporting views (SQL Server, T-SQL)
rpt.vw_monthly_sales: month_start, year_month, year, month, revenue, cancelled_value, net_revenue, units, orders, customers, avg_order_value, mom_growth_pct, yoy_growth_pct, is_complete_month
rpt.vw_country_sales: country_name, is_uk, revenue, orders, customers, revenue_share_pct, revenue_rank
rpt.vw_product_sales: stock_code, description, revenue, cancelled_value, net_revenue, units, orders, customers, revenue_rank, net_revenue_rank, units_rank
rpt.vw_customer_risk: customer_id, cutoff_date, churn_probability, risk_band, segment, home_country, orders_before_cutoff, revenue_before_cutoff, last_purchase_date, days_since_last_purchase
rpt.vw_segment_summary: segment, customers, avg_churn_probability, high_risk_customers, actual_churn_rate
rpt.vw_risk_band_summary: risk_band, customers, min_probability, max_probability, actual_churn_rate
revenue is gross (every sale as invoiced); net_revenue subtracts cancellations.
Money is in pounds sterling (GBP).
