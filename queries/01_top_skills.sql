-- 1. Which skills do job postings ask for the most?
-- Concepts: JOIN, GROUP BY, COUNT, ORDER BY, LIMIT
SELECT s.name          AS skill,
       COUNT(*)        AS jobs
FROM job_skills AS js
JOIN skills     AS s ON s.id = js.skill_id
GROUP BY s.name
ORDER BY jobs DESC, skill
LIMIT 15;
