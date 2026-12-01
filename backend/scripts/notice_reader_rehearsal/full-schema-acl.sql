-- Disposable policy candidate, not a production migration. Keep privileges for the owner.
BEGIN;
REVOKE ALL ON DATABASE notice_rehearsal FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
REVOKE EXECUTE ON ALL ROUTINES IN SCHEMA public FROM PUBLIC;
-- PostgreSQL defaults apply to the creating role, and a schema-local REVOKE
-- cannot cancel the global PUBLIC EXECUTE default.
ALTER DEFAULT PRIVILEGES FOR ROLE notice_rehearsal_app REVOKE EXECUTE ON ROUTINES FROM PUBLIC;
GRANT CONNECT ON DATABASE notice_rehearsal TO archemap_hermes_notice;
GRANT USAGE ON SCHEMA public TO archemap_hermes_notice;
GRANT SELECT (created_at, code, kind) ON public.business_operator_messages TO archemap_hermes_notice;
COMMIT;