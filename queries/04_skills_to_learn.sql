-- 4. Skills missing from the profile most often, only in jobs that pass the filters.
-- Concepts: CTE (WITH), WHERE on a boolean, window function RANK() OVER
WITH filtered_jobs AS (
    SELECT id FROM jobs WHERE passed_filters
)
SELECT RANK() OVER (ORDER BY COUNT(*) DESC)                       AS rank,
       s.name                                                     AS skill,
       COUNT(*)                                                   AS jobs_asking,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM filtered_jobs), 1) AS pct_of_filtered_jobs
FROM job_skills AS js
JOIN filtered_jobs    AS j ON j.id = js.job_id
JOIN skills     AS s ON s.id = js.skill_id
WHERE NOT js.has_it
GROUP BY s.name
ORDER BY rank, skill
LIMIT 15;
