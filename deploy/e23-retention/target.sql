-- Must be included by psql -X with ON_ERROR_STOP=1 inside a transaction.
SELECT 1 / (current_database() = :'expected_database')::integer;
SET LOCAL search_path TO pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SELECT 1 / ((SELECT array_agg(version_num::text) FROM public.alembic_version)
            = ARRAY['e23ret001'])::integer;
-- An absent revision row must also fail closed.
SELECT 1 / (EXISTS (SELECT FROM public.alembic_version))::integer;
