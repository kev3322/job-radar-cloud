-- For databases created before schema.sql had these columns (new databases already have them).
-- Safe to run again: it changes nothing the second time.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS study     TEXT NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS closes_on DATE;
