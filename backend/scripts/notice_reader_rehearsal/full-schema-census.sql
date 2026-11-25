-- Effective ACLs, not raw GRANT rows: PostgreSQL includes PUBLIC and role inheritance.
WITH relations AS (
    SELECT oid, relname, relkind FROM pg_class WHERE relnamespace = 'public'::regnamespace
        AND relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
), columns AS (
    SELECT r.oid, r.relname, a.attname, a.attnum FROM relations r JOIN pg_attribute a ON a.attrelid = r.oid
        WHERE r.relkind <> 'S' AND a.attnum > 0 AND NOT a.attisdropped
), routines AS (
    SELECT oid, oid::regprocedure::text AS name, prorettype = 'trigger'::regtype AS is_trigger, prosecdef
    FROM pg_proc WHERE pronamespace = 'public'::regnamespace
), privileges AS (
    SELECT 'database' AS scope, current_database() AS object, p AS privilege
    FROM unnest(ARRAY['CONNECT','CREATE','TEMP']) p WHERE has_database_privilege(:'role', current_database(), p)
    UNION ALL
    SELECT 'schema', 'public', p FROM unnest(ARRAY['USAGE','CREATE']) p
        WHERE has_schema_privilege(:'role', 'public', p)
    UNION ALL
    SELECT 'relation', r.relname, p FROM relations r,
        unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
        WHERE r.relkind <> 'S' AND has_table_privilege(:'role', r.oid, p)
    UNION ALL
    SELECT 'column', c.relname || '.' || c.attname, p FROM columns c,
        unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) p WHERE has_column_privilege(:'role', c.oid, c.attnum, p)
    UNION ALL
    SELECT 'sequence', r.relname, p FROM relations r, unnest(ARRAY['USAGE','SELECT','UPDATE']) p
        WHERE r.relkind = 'S' AND has_sequence_privilege(:'role', r.oid, p)
    UNION ALL
    SELECT 'routine', r.name, 'EXECUTE' FROM routines r WHERE has_function_privilege(:'role', r.oid, 'EXECUTE')
)
SELECT json_build_object(
    'relations', (SELECT count(*) FROM relations WHERE relkind <> 'S'),
    'columns', (SELECT count(*) FROM columns),
    'sequences', (SELECT count(*) FROM relations WHERE relkind = 'S'),
    'routines', (SELECT coalesce(json_agg(name ORDER BY name), '[]') FROM routines),
    'non_trigger_routines', (SELECT count(*) FROM routines WHERE NOT is_trigger),
    'security_definers', (SELECT count(*) FROM routines WHERE prosecdef),
    'unsupported', json_build_object(
        'additional_schemas', (SELECT count(*) FROM pg_namespace
            WHERE nspname NOT IN ('public','pg_catalog','pg_toast','information_schema')),
        'standalone_types', (SELECT count(*) FROM pg_type WHERE typnamespace = 'public'::regnamespace
            AND (typrelid = 0 AND typelem = 0 OR typrelid IN (SELECT oid FROM pg_class WHERE relkind = 'c'))),
        'extensions', (SELECT count(*) FROM pg_extension WHERE extname <> 'plpgsql'),
        'foreign_wrappers', (SELECT count(*) FROM pg_foreign_data_wrapper),
        'large_objects', (SELECT count(*) FROM pg_largeobject_metadata)
    ),
    'privileges', (SELECT json_agg(json_build_array(scope, object, privilege) ORDER BY scope, object, privilege)
                   FROM privileges)
);
