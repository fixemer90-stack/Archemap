BEGIN;
SET LOCAL search_path TO pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SELECT 1 / (current_database() = :'expected_database' AND current_user = :'expected_user'
            AND session_user = :'expected_user')::integer AS target_ok \gset
-- Suppress counters; do not announce success until COMMIT has returned.
SELECT public.e23_expire_analytics() AS counters \gset
COMMIT;
SELECT 1;
