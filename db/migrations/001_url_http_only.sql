-- For databases created before schema.sql had this constraint (new databases already have it).
-- Run once:  python run_query.py db/migrations/001_url_http_only.sql
-- Clears any stored link that is not http(s), then makes PostgreSQL reject them from now on.
UPDATE jobs SET url = '' WHERE url <> '' AND url !~* '^https?://';

ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_url_http;
ALTER TABLE jobs ADD CONSTRAINT jobs_url_http CHECK (url = '' OR url ~* '^https?://');

SELECT COUNT(*) AS jobs, COUNT(*) FILTER (WHERE url = '') AS without_link FROM jobs;
