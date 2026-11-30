-- Run only after draining/removing all consumers of the new credential.
-- Existing connections are deliberately not killed. Failure leaves login unchanged.
BEGIN;
\ir target.sql
\ir boundary.sql
ALTER ROLE e23_app NOLOGIN;
SELECT 1 / (NOT EXISTS (SELECT FROM pg_stat_activity WHERE usename = 'e23_app'))::integer;
COMMIT;
