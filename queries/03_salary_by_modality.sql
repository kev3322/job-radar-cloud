-- 3. Average monthly salary in USD by work mode (remote / hybrid / onsite).
-- Concepts: NULL handling with COALESCE, COUNT(column) skips NULLs, FILTER
-- Many postings publish no salary, so we also show how many do.
SELECT modality,
       COUNT(*)                                        AS jobs,
       COUNT(*) FILTER (WHERE salary_usd_month_min IS NOT NULL
                           OR salary_usd_month_max IS NOT NULL) AS with_salary,
       -- midpoint of the range; if only one end is known, use that one
       ROUND(AVG((COALESCE(salary_usd_month_min, salary_usd_month_max)
                + COALESCE(salary_usd_month_max, salary_usd_month_min)) / 2)) AS avg_usd_month
FROM jobs
GROUP BY modality
ORDER BY jobs DESC;
