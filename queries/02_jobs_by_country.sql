-- 2. How many jobs per country, and how well do they fit the profile?
-- Concepts: arrays, unnest (one row per country of each job), AVG, ROUND
-- A job open to [Peru, Chile] counts once for each country.
SELECT country,
       COUNT(*)           AS jobs,
       ROUND(AVG(score))  AS avg_score
FROM jobs
CROSS JOIN LATERAL unnest(countries) AS country
GROUP BY country
ORDER BY jobs DESC, country;
