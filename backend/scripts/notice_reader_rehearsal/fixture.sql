CREATE DATABASE notice_rehearsal;
CREATE ROLE archemap_hermes_notice LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD NULL;
ALTER ROLE archemap_hermes_notice SET default_transaction_read_only = on;
-- Synthetic-only evidence: observe the actual command issuing SET TRANSACTION READ ONLY.
ALTER ROLE archemap_hermes_notice SET log_statement = 'all';
\connect notice_rehearsal
REVOKE ALL ON DATABASE notice_rehearsal FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
GRANT CONNECT ON DATABASE notice_rehearsal TO archemap_hermes_notice;
GRANT USAGE ON SCHEMA public TO archemap_hermes_notice;

-- Shape copied from e23s07b001; not a full application schema or migration run.
CREATE TABLE public.business_operator_messages (
    message_key varchar(120) PRIMARY KEY,
    code varchar(40) NOT NULL,
    kind varchar(8) NOT NULL CHECK (kind IN ('opened', 'reminder', 'resolved', 'digest')),
    created_at timestamptz NOT NULL,
    payload jsonb NOT NULL
);
CREATE INDEX ix_business_operator_messages_time ON public.business_operator_messages (created_at);
CREATE TABLE public.unrelated_private_table (secret text);
INSERT INTO public.unrelated_private_table VALUES ('synthetic-private');
CREATE FUNCTION public.private_fn() RETURNS text LANGUAGE sql SECURITY DEFINER
    SET search_path = pg_catalog AS $$ SELECT secret FROM public.unrelated_private_table $$;
GRANT SELECT (created_at, code, kind) ON public.business_operator_messages TO archemap_hermes_notice;

INSERT INTO public.business_operator_messages
SELECT 'synthetic-key-' || i, 'projection_backlog', CASE WHEN i % 2 = 0 THEN 'resolved' ELSE 'opened' END,
       now() - interval '3 minutes' + i * interval '1 second', '{"synthetic_payload":"not-on-wire"}'::jsonb
FROM generate_series(1, 52) AS rows(i);
INSERT INTO public.business_operator_messages VALUES
    ('synthetic-key-duplicate', 'projection_backlog', 'opened',
        (SELECT created_at FROM public.business_operator_messages WHERE message_key = 'synthetic-key-1'), '{}'),
    ('synthetic-key-unknown', 'unknown_code', 'opened', now() - interval '30 seconds', '{}'),
    ('synthetic-key-reminder', 'projection_backlog', 'reminder', now() - interval '30 seconds', '{}'),
    ('synthetic-key-old', 'projection_backlog', 'opened', now() - interval '25 hours', '{}');
