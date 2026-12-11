-- 5. Which skills are growing? Jobs per skill per week, compared with the previous week.
-- Concepts: date_trunc, CTE, window function LAG() OVER (PARTITION BY ... ORDER BY ...)
-- Needs data from more than one week: run save_jobs.py regularly.
WITH weekly AS (
    SELECT s.name                              AS skill,
           date_trunc('week', j.first_seen_at) AS week,
           COUNT(*)                            AS jobs
    FROM job_skills AS js
    JOIN jobs       AS j ON j.id = js.job_id
    JOIN skills     AS s ON s.id = js.skill_id
    GROUP BY 1, 2
)
SELECT skill,
       week::date                                                  AS week,
       jobs,
       jobs - LAG(jobs) OVER (PARTITION BY skill ORDER BY week)    AS change_vs_previous_week
FROM weekly
ORDER BY week DESC, change_vs_previous_week DESC NULLS LAST, jobs DESC
LIMIT 20;
