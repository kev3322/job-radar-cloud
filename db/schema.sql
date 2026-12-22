-- Schema for jobs collected by job-radar.
-- No schema name is hard-coded, so tests can load it into a throwaway schema.

-- One row per job posting. job_key = "source:id" (job_radar.models.Job.key), unique.
CREATE TABLE IF NOT EXISTS jobs (
    id                   BIGSERIAL PRIMARY KEY,
    job_key              TEXT        NOT NULL UNIQUE,
    source               TEXT        NOT NULL,
    title                TEXT        NOT NULL,
    company              TEXT        NOT NULL DEFAULT '',
    url                  TEXT        NOT NULL
                         CONSTRAINT jobs_url_http CHECK (url = '' OR url ~* '^https?://'),
    location             TEXT        NOT NULL DEFAULT '',
    countries            TEXT[]      NOT NULL DEFAULT '{}',
    modality             TEXT        NOT NULL DEFAULT 'unknown'
                         CHECK (modality IN ('remote', 'hybrid', 'onsite', 'unknown')),
    salary_usd_month_min NUMERIC(12, 2),
    salary_usd_month_max NUMERIC(12, 2),
    score                SMALLINT    NOT NULL DEFAULT 0 CHECK (score BETWEEN 0 AND 100),
    passed_filters       BOOLEAN     NOT NULL DEFAULT FALSE,  -- passed the config.yaml filters
    posted_at            TIMESTAMPTZ,
    study                TEXT        NOT NULL DEFAULT '',     -- degree asked for ("Titulado en Contabilidad")
    closes_on            DATE,                                -- last day to apply, when the posting says it
    first_seen_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every skill name once ("Python", "Docker"...).
CREATE TABLE IF NOT EXISTS skills (
    id   SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

-- Which skills each job asks for, and whether the profile has them.
CREATE TABLE IF NOT EXISTS job_skills (
    job_id   BIGINT  NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    skill_id INTEGER NOT NULL REFERENCES skills (id),
    has_it   BOOLEAN NOT NULL,  -- TRUE = in the profile, FALSE = missing from it
    PRIMARY KEY (job_id, skill_id)
);

-- The primary key already covers lookups by job_id; this one serves "jobs per skill".
CREATE INDEX IF NOT EXISTS job_skills_skill_idx ON job_skills (skill_id);
-- For "what is new this week" queries.
CREATE INDEX IF NOT EXISTS jobs_first_seen_idx ON jobs (first_seen_at);
