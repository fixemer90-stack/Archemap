BEGIN READ ONLY;
SET LOCAL search_path TO pg_catalog, pg_temp;
SET LOCAL timezone = 'UTC';
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '10s';
SELECT 1 / (current_database() = :'expected_database' AND current_user = :'expected_user'
            AND session_user = :'expected_user')::integer AS target_ok \gset
-- Reject missing, NULL, future and stale watermarks. No business rows or cutoff values leave PostgreSQL.
SELECT 1 / (count(*) = 1 AND count(*) FILTER (WHERE expired_through BETWEEN
     clock_timestamp() - interval '90 days 20 minutes' AND clock_timestamp() - interval '90 days') = 1)::integer
FROM public.e23_retention_coverage;
COMMIT;
