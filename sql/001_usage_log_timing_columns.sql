-- Adds the per-request timing breakdown to the usage log.
--
-- Additive and nullable: existing rows keep NULL, no table rewrite, and an API
-- version that does not know these columns keeps working. The API checks for
-- the columns at startup and only writes them when they exist, so this can be
-- applied before OR after the code is deployed (a restart picks it up).
--
-- tmpl_api_usage_log is partitioned; ALTER TABLE on the parent applies to every
-- existing and future partition.
--
-- Meaning (milliseconds unless noted):
--   auth_ms         API-key lookup
--   db_ms           Postgres query time inside the route handler
--   athena_ms       Athena query time inside the route handler
--   response_bytes  response body size from Content-Length (NULL when streamed)

ALTER TABLE tmpl_api_usage_log
    ADD COLUMN IF NOT EXISTS auth_ms        integer,
    ADD COLUMN IF NOT EXISTS db_ms          integer,
    ADD COLUMN IF NOT EXISTS athena_ms      integer,
    ADD COLUMN IF NOT EXISTS response_bytes bigint;
