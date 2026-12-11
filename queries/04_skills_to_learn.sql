-- 4. Skills you are missing most often, only in jobs that pass your filters.
-- Concepts: CTE (WITH), WHERE on a boolean, window function RANK() OVER
WITH my_jobs AS (
    SELECT id FROM jobs WHERE passed_filters
)
SELECT RANK() OVER (ORDER BY COUNT(*) DESC)                       AS rank,
       s.name                                                     AS skill,
       COUNT(*)                                                   AS jobs_asking,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM my_jobs), 1) AS pct_of_my_jobs
FROM job_skills AS js
JOIN my_jobs    AS j ON j.id = js.job_id
JOIN skills     AS s ON s.id = js.skill_id
WHERE NOT js.has_it
GROUP BY s.name
ORDER BY rank, skill
LIMIT 15;
