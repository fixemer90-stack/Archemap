-- Shared effective ACL verification, including privileges inherited from PUBLIC.
DO $$
DECLARE
    actor record;
    rel record;
    priv text;
BEGIN
    IF (SELECT count(*) FROM pg_roles WHERE rolname IN
         ('e23_app','e23_expiry','e23_erasure','e23_expiry_reader')) <> 4 THEN
        RAISE EXCEPTION 'E23 role inventory incomplete';
    END IF;
    FOR actor IN SELECT * FROM pg_roles WHERE rolname IN
         ('e23_app','e23_expiry','e23_erasure','e23_expiry_reader') LOOP
        IF actor.rolsuper OR actor.rolcreatedb OR actor.rolcreaterole OR actor.rolinherit
           OR actor.rolreplication OR actor.rolbypassrls
           OR EXISTS (SELECT FROM pg_auth_members WHERE member = actor.oid OR roleid = actor.oid)
           OR EXISTS (SELECT FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass
                      AND refobjid = actor.oid AND deptype = 'o')
           OR has_database_privilege(actor.oid, current_database(), 'CREATE')
           OR EXISTS (SELECT FROM pg_namespace WHERE nspname NOT LIKE 'pg_temp_%'
                      AND nspname NOT LIKE 'pg_toast_temp_%'
                      AND has_schema_privilege(actor.oid, oid, 'CREATE'))
           OR NOT has_database_privilege(actor.oid, current_database(), 'CONNECT')
           OR NOT has_schema_privilege(actor.oid, 'public', 'USAGE') THEN
            RAISE EXCEPTION 'E23 privileged, unbound or owning role';
        END IF;
        IF has_function_privilege(actor.oid,'public.e23_expire_analytics()','EXECUTE')
                <> (actor.rolname IN ('e23_expiry','e23_erasure'))
           OR has_function_privilege(actor.oid,'public.e23_erase_analytics(uuid)','EXECUTE')
                <> (actor.rolname = 'e23_erasure')
           OR EXISTS (SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                      WHERE n.nspname NOT IN ('pg_catalog','information_schema')
                        AND (p.proname LIKE 'e23\_%' OR p.prosecdef) AND p.oid NOT IN
                          ('public.e23_expire_analytics()'::regprocedure, 'public.e23_erase_analytics(uuid)'::regprocedure)
                        AND has_function_privilege(actor.oid,p.oid,'EXECUTE')) THEN
            RAISE EXCEPTION 'E23 effective function boundary mismatch';
        END IF;
        FOR rel IN SELECT c.oid, c.relname, c.relkind FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE c.relkind IN ('r','p','v','m','f','S') AND n.nspname NOT IN ('pg_catalog','information_schema')
              AND n.nspname NOT LIKE 'pg_temp_%' AND n.nspname NOT LIKE 'pg_toast%'
        LOOP
            IF actor.rolname = 'e23_app' AND rel.relkind <> 'S' AND rel.relname NOT IN
                  ('e23_retention_gate','e23_erasure_fences','e23_child_usage_lineage','alembic_version') THEN
                IF has_table_privilege(actor.oid,rel.oid,'TRUNCATE,REFERENCES,TRIGGER') OR
                   has_any_column_privilege(actor.oid,rel.oid,'REFERENCES') OR
                   (rel.relname = 'business_daily_count_contributions' AND NOT
                        (has_table_privilege(actor.oid,rel.oid,'INSERT') AND
                         has_table_privilege(actor.oid,rel.oid,'SELECT'))) THEN
                    RAISE EXCEPTION 'E23 app relation boundary mismatch';
                END IF;
                CONTINUE;
            END IF;
            IF rel.relkind = 'S' THEN
                IF has_sequence_privilege(actor.oid, rel.oid, 'USAGE,SELECT,UPDATE') THEN
                    RAISE EXCEPTION 'E23 unexpected sequence access';
                END IF;
                CONTINUE;
            END IF;
            FOREACH priv IN ARRAY ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'] LOOP
                IF rel.relname = 'e23_retention_coverage' AND priv = 'SELECT' THEN
                    CONTINUE;
                END IF;
                IF has_table_privilege(actor.oid,rel.oid,priv) THEN
                    RAISE EXCEPTION 'E23 unexpected application relation access';
                END IF;
                IF priv IN ('SELECT','INSERT','UPDATE','REFERENCES') THEN
                    IF has_any_column_privilege(actor.oid,rel.oid,priv) THEN
                        RAISE EXCEPTION 'E23 unexpected application column access';
                    END IF;
                END IF;
            END LOOP;
        END LOOP;
    END LOOP;
    IF NOT has_table_privilege('e23_expiry_reader','public.e23_retention_coverage','SELECT') THEN
        RAISE EXCEPTION 'E23 readback privilege missing';
    END IF;
END $$;
