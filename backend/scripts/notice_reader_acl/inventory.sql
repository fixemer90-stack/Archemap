-- Fixed, catalog-only E23 inventory. Never selects notice rows or passwords.
WITH objects(class, oid, flavor, owner, acl) AS (
    SELECT 'db', oid, 'd', datdba, datacl FROM pg_database
    UNION ALL SELECT 'schema', oid, 'n', nspowner, nspacl FROM pg_namespace
    UNION ALL SELECT 'rel', oid, CASE WHEN relkind = 'S' THEN 's' ELSE 'r' END, relowner, relacl
        FROM pg_class WHERE relnamespace = 'public'::regnamespace
    UNION ALL SELECT 'routine', oid, 'f', proowner, proacl FROM pg_proc
        WHERE pronamespace = 'public'::regnamespace OR (pronamespace = 'pg_catalog'::regnamespace AND proname ~ '^(lo_|loread$|lowrite$)')
), entries AS (
    SELECT class, o.oid, 0 AS sub, pg_get_userbyid(e.grantor)::text AS grantor,
           CASE WHEN e.grantee = 0 THEN NULL ELSE pg_get_userbyid(e.grantee)::text END AS grantee,
           e.privilege_type, e.is_grantable
    FROM objects o CROSS JOIN LATERAL aclexplode(coalesce(o.acl, acldefault(o.flavor::"char", o.owner))) e
    UNION ALL
    SELECT 'column', c.oid, a.attnum, pg_get_userbyid(e.grantor),
           CASE WHEN e.grantee = 0 THEN NULL ELSE pg_get_userbyid(e.grantee)::text END,
           e.privilege_type, e.is_grantable
    FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid CROSS JOIN LATERAL aclexplode(a.attacl) e
    WHERE c.relnamespace = 'public'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
    UNION ALL
    SELECT 'default', d.oid, 0, pg_get_userbyid(e.grantor),
           CASE WHEN e.grantee = 0 THEN NULL ELSE pg_get_userbyid(e.grantee)::text END,
           e.privilege_type, e.is_grantable
    FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) e
), catalog(section, item) AS (
    SELECT 'identity', jsonb_build_array((pg_control_system()).system_identifier::text,
        current_database(), current_user, current_setting('server_version_num'),
        current_setting('lo_compat_privileges'), inet_client_addr())
    UNION ALL SELECT 'revision', to_jsonb(version_num) FROM public.alembic_version
    UNION ALL SELECT 'db', jsonb_build_array(oid::bigint, datname, pg_get_userbyid(datdba), datallowconn, datistemplate)
        FROM pg_database
    UNION ALL SELECT 'schema', jsonb_build_array(oid::bigint, nspname, pg_get_userbyid(nspowner)) FROM pg_namespace
    UNION ALL SELECT 'rel', jsonb_build_array(oid::bigint, relname, relkind, pg_get_userbyid(relowner), relrowsecurity, relforcerowsecurity)
        FROM pg_class WHERE relnamespace = 'public'::regnamespace
    UNION ALL SELECT 'view', jsonb_build_array(oid::bigint, reloptions, pg_relation_is_updatable(oid, true),
        encode(sha256(convert_to(regexp_replace(btrim(pg_get_viewdef(oid, true)), '[[:space:]]+', ' ', 'g'), 'UTF8')), 'hex'))
        FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'v'
    UNION ALL SELECT 'column', jsonb_build_array(a.attrelid::bigint, a.attnum, a.attname, format_type(a.atttypid, a.atttypmod))
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
        WHERE c.relnamespace = 'public'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
    UNION ALL SELECT 'routine', jsonb_build_array(p.oid::bigint, proname, oidvectortypes(proargtypes),
        pg_get_userbyid(proowner), prokind, format_type(prorettype, NULL), proretset, prosecdef, lanname, proconfig,
        md5(to_jsonb(p)::text), pronamespace = 'public'::regnamespace)
        FROM (SELECT oid, proname, proowner, prokind, prorettype, prosecdef, pronamespace, prosrc,
                     probin, proconfig, proargtypes, prolang, provolatile, proparallel, proretset,
                     proallargtypes, proargmodes, proargnames, proargdefaults, prosqlbody, prosupport
              FROM pg_proc) p JOIN pg_language l ON l.oid = p.prolang
        WHERE pronamespace = 'public'::regnamespace OR (pronamespace = 'pg_catalog'::regnamespace AND proname ~ '^(lo_|loread$|lowrite$)')
    UNION ALL SELECT 'role', jsonb_build_array(rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
        rolcanlogin, rolreplication, rolbypassrls, rolpassword IS NOT NULL, rolconnlimit, rolvaliduntil::text,
        has_database_privilege(oid, current_database(), 'CONNECT'), has_schema_privilege(oid, 'public', 'CREATE'))
        FROM pg_authid
    UNION ALL SELECT 'membership', jsonb_build_array(pg_get_userbyid(roleid), pg_get_userbyid(member),
        pg_get_userbyid(grantor), admin_option, inherit_option, set_option) FROM pg_auth_members
    UNION ALL SELECT 'setting', jsonb_build_array(setdatabase::bigint, CASE WHEN setrole = 0 THEN NULL ELSE pg_get_userbyid(setrole)::text END,
        md5(setconfig::text)) FROM pg_db_role_setting
    UNION ALL SELECT 'default', jsonb_build_array(pg_get_userbyid(defaclrole), defaclnamespace::bigint, defaclobjtype,
        (SELECT coalesce(jsonb_agg(jsonb_build_array(grantor, grantee, privilege_type, is_grantable)
                ORDER BY grantor, grantee, privilege_type, is_grantable), '[]'::jsonb)
            FROM entries e WHERE e.class = 'default' AND e.oid = d.oid)) FROM pg_default_acl d
    UNION ALL SELECT 'acl', jsonb_build_array(class, oid::bigint, sub, grantor, grantee, privilege_type, is_grantable)
        FROM entries WHERE class <> 'default'
    UNION ALL SELECT 'extension', jsonb_build_array(extname, extversion) FROM pg_extension
    UNION ALL SELECT 'type', jsonb_build_array(oid::bigint, typname, typtype) FROM pg_type
        WHERE typnamespace = 'public'::regnamespace AND (typrelid = 0 AND typelem = 0
            OR typrelid IN (SELECT oid FROM pg_class WHERE relkind = 'c'))
    UNION ALL SELECT 'fdw', to_jsonb(fdwname) FROM pg_foreign_data_wrapper
    UNION ALL SELECT 'large_object', to_jsonb(oid::bigint) FROM pg_largeobject_metadata
    UNION ALL SELECT 'reader_dependency', jsonb_build_array(dbid::bigint, classid::regclass::text, objid::bigint, objsubid, deptype)
        FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass
            AND refobjid = (SELECT oid FROM pg_authid WHERE rolname = 'archemap_hermes_notice')
)
SELECT section, item::text FROM catalog ORDER BY section, item LIMIT 12001;
