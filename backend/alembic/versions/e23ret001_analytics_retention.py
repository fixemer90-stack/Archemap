"""E23 fixed-privilege analytics expiry and account erasure."""

from alembic import op

revision: str = "e23ret001"
down_revision: str = "e23d7b001"
branch_labels: str | None = None
depends_on: str | None = None

# Only the effective owner of the protected gate can use its transient DELETE capability.
# The application may have table DML, but a caller-set GUC cannot authorize a deletion.
_GUARDS = (
    ("reject_business_event_mutation", "business events are append-only", "55000"),
    ("business_usage_reject_mutation", "usage evidence is append-only", "23514"),
    ("guard_self_readiness_evidence", "Self readiness evidence is write-once", "55000"),
)
_READINESS_WRITES = """
    IF TG_OP = 'INSERT' THEN
        IF NEW.observed_at IS NULL THEN
            RETURN NEW;
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF OLD.observed_at IS NULL AND NEW.observed_at IS NOT NULL
           AND ROW(NEW.event_id, NEW.report_id, NEW.owner_id, NEW.generation_id, NEW.publish_not_before)
               IS NOT DISTINCT FROM
               ROW(OLD.event_id, OLD.report_id, OLD.owner_id, OLD.generation_id, OLD.publish_not_before) THEN
            RETURN NEW;
        END IF;
    END IF;
"""


def _ddl(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def _guard_functions(*, retention: bool) -> None:
    for name, message, code in _GUARDS:
        allowed = _READINESS_WRITES if name == "guard_self_readiness_evidence" else ""
        if retention:
            allowed += """
                IF TG_OP = 'DELETE' AND current_user = (
                    SELECT pg_get_userbyid(relowner) FROM pg_class
                    WHERE oid = 'public.e23_retention_gate'::regclass
                ) THEN
                    IF (SELECT deleting FROM public.e23_retention_gate WHERE singleton) THEN
                        IF TG_LEVEL = 'ROW' THEN
                            RETURN OLD;
                        END IF;
                        RETURN NULL;
                    END IF;
                END IF;
            """
        op.execute(f"""
            CREATE OR REPLACE FUNCTION public.{name}() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
            BEGIN
                {allowed}
                RAISE EXCEPTION '{message}' USING ERRCODE = '{code}';
            END;
            $$
        """)


def upgrade() -> None:
    _ddl(
        """
        CREATE TABLE public.e23_retention_gate (
            singleton boolean PRIMARY KEY CHECK (singleton),
            deleting boolean NOT NULL,
            used boolean NOT NULL,
            expired_through timestamptz,
            d7_affected_before timestamptz
        )
    """,
        "REVOKE ALL ON TABLE public.e23_retention_gate FROM PUBLIC",
        """
        INSERT INTO public.e23_retention_gate (singleton, deleting, used) VALUES (true, false, false)
    """,
        """
        -- This non-updatable view exposes only aggregate expiry boundaries,
        -- never the gate state or any permission to change it.
        CREATE VIEW public.e23_retention_coverage AS
            SELECT expired_through, d7_affected_before FROM public.e23_retention_gate WHERE singleton OFFSET 0
    """,
        "REVOKE ALL ON TABLE public.e23_retention_coverage FROM PUBLIC",
        "GRANT SELECT ON TABLE public.e23_retention_coverage TO PUBLIC",
        """

        -- Operational handoff fence, not the independent backup-restore journal.
        -- Only a bounded digest of a random account UUID is kept here, not the UUID.
        CREATE TABLE public.e23_erasure_fences (
            owner_digest bytea PRIMARY KEY,
            expires_at timestamptz NOT NULL
        )
    """,
        "REVOKE ALL ON TABLE public.e23_erasure_fences FROM PUBLIC",
        """
        -- Only the projector establishes this proof in the same statement as the
        -- grouped upsert. Delivered legacy rows cannot establish contribution.
        CREATE TABLE public.business_daily_count_contributions (
            event_id uuid PRIMARY KEY REFERENCES public.business_events(id) ON DELETE CASCADE
        )
    """,
        "REVOKE ALL ON TABLE public.business_daily_count_contributions FROM PUBLIC",
        """

        -- Capture Child lineage once so the segment/profile can later disappear
        -- without making the analytics row impossible to erase by owner.
        CREATE TABLE public.e23_child_usage_lineage (
            segment_id uuid PRIMARY KEY REFERENCES public.business_child_usage_projection(segment_id) ON DELETE CASCADE,
            owner_id uuid NOT NULL
        )
    """,
        "REVOKE ALL ON TABLE public.e23_child_usage_lineage FROM PUBLIC",
        """
        CREATE INDEX e23_child_usage_lineage_owner_idx ON public.e23_child_usage_lineage(owner_id)
    """,
        """
        CREATE INDEX e23_events_subject_idx ON public.business_events(subject_id) WHERE subject_id IS NOT NULL
    """,
        """
        CREATE INDEX e23_events_account_entity_idx ON public.business_events(entity_id)
            WHERE event_type IN ('registration_completed', 'account_verified')
    """,
        """
        CREATE INDEX e23_self_readiness_owner_idx ON public.business_self_readiness_evidence(owner_id)
    """,
    )
    _guard_functions(retention=True)
    _ddl(
        """
        CREATE FUNCTION public.e23_lock_analytics_insert() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF TG_RELID NOT IN ('public.business_events'::regclass, 'public.analytics_attributions'::regclass,
                                'public.business_child_usage_projection'::regclass) THEN
                RAISE EXCEPTION 'unexpected E23 trigger relation' USING ERRCODE = '42501';
            END IF;
            -- Serialize monitored writers with retention. Old repeatable-read
            -- snapshots fail serialization rather than overlooking an erasure.
            PERFORM FROM public.e23_retention_gate WHERE singleton FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'E23 retention gate missing' USING ERRCODE = '55000';
            END IF;
            RETURN NULL;
        END;
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_lock_analytics_insert() FROM PUBLIC",
        """
        CREATE TRIGGER e23_events_lock_insert BEFORE INSERT ON public.business_events
            FOR EACH STATEMENT EXECUTE FUNCTION public.e23_lock_analytics_insert()
    """,
        """
        CREATE TRIGGER e23_attribution_lock_insert BEFORE INSERT OR UPDATE ON public.analytics_attributions
            FOR EACH STATEMENT EXECUTE FUNCTION public.e23_lock_analytics_insert()
    """,
        """
        CREATE TRIGGER e23_child_usage_lock_insert BEFORE INSERT ON public.business_child_usage_projection
            FOR EACH STATEMENT EXECUTE FUNCTION public.e23_lock_analytics_insert()
    """,
        """
        CREATE FUNCTION public.e23_check_analytics_owner(p_owner uuid) RETURNS void
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF NOT EXISTS (SELECT FROM public.users WHERE id = p_owner) THEN
                RAISE EXCEPTION 'account analytics recording is not admissible' USING ERRCODE = '55000';
            END IF;
            IF EXISTS (
                SELECT FROM public.e23_erasure_fences
                WHERE owner_digest = sha256(uuid_send(p_owner)) AND expires_at > clock_timestamp()
            ) THEN
                -- Only this deliberate privacy suppression is recoverable by the emitter.
                RAISE EXCEPTION 'account analytics recording is not admissible' USING ERRCODE = 'P2301';
            END IF;
        END;
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_check_analytics_owner(uuid) FROM PUBLIC",
        """
        CREATE FUNCTION public.e23_guard_analytics_owner() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE account_id uuid;
        BEGIN
            IF TG_RELID = 'public.analytics_attributions'::regclass THEN
                account_id := NEW.owner_id;
            ELSIF TG_RELID <> 'public.business_events'::regclass THEN
                RAISE EXCEPTION 'unexpected E23 trigger relation' USING ERRCODE = '42501';
            ELSIF NEW.event_type IN ('registration_completed', 'account_verified') THEN
                account_id := NEW.entity_id;
            ELSE
                account_id := NEW.subject_id;
            END IF;
            IF account_id IS NOT NULL THEN
                PERFORM public.e23_check_analytics_owner(account_id);
            END IF;
            IF TG_RELID = 'public.business_events'::regclass THEN
                IF NEW.subject_id IS NOT NULL AND NEW.subject_id IS DISTINCT FROM account_id THEN
                    PERFORM public.e23_check_analytics_owner(NEW.subject_id);
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_guard_analytics_owner() FROM PUBLIC",
        """
        CREATE TRIGGER e23_events_analytics_owner BEFORE INSERT ON public.business_events
            FOR EACH ROW EXECUTE FUNCTION public.e23_guard_analytics_owner()
    """,
        """
        CREATE TRIGGER e23_attribution_analytics_owner BEFORE INSERT OR UPDATE ON public.analytics_attributions
            FOR EACH ROW EXECUTE FUNCTION public.e23_guard_analytics_owner()
    """,
        """
        CREATE FUNCTION public.e23_capture_child_usage_lineage() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS $$
        DECLARE account_id uuid;
        BEGIN
            IF TG_RELID <> 'public.business_child_usage_projection'::regclass THEN
                RAISE EXCEPTION 'unexpected E23 trigger relation' USING ERRCODE = '42501';
            END IF;
            IF NEW.segment_created_at <= clock_timestamp() - interval '90 days' THEN
                RAISE EXCEPTION 'expired Child usage cannot be projected' USING ERRCODE = '55000';
            END IF;
            SELECT p.owner_user_id INTO account_id
            FROM public.child_segment_generations AS s
            JOIN public.child_profiles AS p ON p.id = s.child_profile_id
            WHERE s.id = NEW.segment_id AND s.created_at = NEW.segment_created_at
            FOR SHARE OF s, p;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Child usage source lineage not found' USING ERRCODE = '55000';
            END IF;
            PERFORM public.e23_check_analytics_owner(account_id);
            INSERT INTO public.e23_child_usage_lineage(segment_id, owner_id) VALUES (NEW.segment_id, account_id);
            RETURN NEW;
        END;
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_capture_child_usage_lineage() FROM PUBLIC",
        """
        CREATE TRIGGER e23_child_usage_capture_lineage AFTER INSERT ON public.business_child_usage_projection
            FOR EACH ROW EXECUTE FUNCTION public.e23_capture_child_usage_lineage()
    """,
        "LOCK TABLE public.child_segment_generations, public.child_profiles IN SHARE MODE",
        """
        INSERT INTO public.e23_child_usage_lineage(segment_id, owner_id)
        SELECT u.segment_id, p.owner_user_id
        FROM public.business_child_usage_projection AS u
        JOIN public.child_segment_generations AS s ON s.id = u.segment_id AND s.created_at = u.segment_created_at
        JOIN public.child_profiles AS p ON p.id = s.child_profile_id
    """,
    )
    _ddl(
        """
        CREATE FUNCTION public.e23_retention_event_ids(p_owner uuid, p_cutoff timestamptz) RETURNS SETOF uuid
        LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
            SELECT e.id FROM public.business_events AS e
            WHERE (p_cutoff IS NOT NULL AND e.occurred_at <= p_cutoff)
               OR (p_owner IS NOT NULL AND e.event_type IN ('registration_completed', 'account_verified')
                   AND e.entity_id = p_owner)
               OR (p_owner IS NOT NULL AND e.subject_id = p_owner)
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_retention_event_ids(uuid,timestamptz) FROM PUBLIC",
        """
        CREATE FUNCTION public.e23_remove_analytics(p_owner uuid, p_expire boolean) RETURNS jsonb
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS $$
        DECLARE
            as_of timestamptz;
            cutoff timestamptz;
            d7_affected timestamptz;
            events_removed bigint;
            outbox_removed bigint;
            readiness_removed bigint;
            conversions_removed bigint;
            attributions_removed bigint;
            daily_changed bigint;
            child_removed bigint;
            transport_removed bigint := 0;
        BEGIN
            IF (p_expire AND p_owner IS NOT NULL) OR (NOT p_expire AND p_owner IS NULL) THEN
                RAISE EXCEPTION 'invalid E23 retention operation' USING ERRCODE = '22023';
            END IF;
            -- A dump/restore without ACLs silently gives functions their default
            -- PUBLIC EXECUTE. Fail closed until the secure ACL is restored.
            IF EXISTS (
                SELECT FROM pg_proc AS p
                CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) AS a
                WHERE p.oid IN ('public.e23_expire_analytics()'::regprocedure,
                                'public.e23_erase_analytics(uuid)'::regprocedure)
                  AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'
            ) THEN
                RAISE EXCEPTION 'E23 retention requires private entrypoint ACLs' USING ERRCODE = '42501';
            END IF;
            IF current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'E23 retention requires READ COMMITTED' USING ERRCODE = '25000';
            END IF;
            PERFORM set_config('synchronous_commit', 'on', true);

            -- Match the live projector/digest slot and Child backfill apply lock.
            PERFORM pg_advisory_xact_lock(2307, 1);
            PERFORM pg_advisory_xact_lock(71002309::bigint);
            UPDATE public.e23_retention_gate SET deleting = true, used = true WHERE singleton;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'E23 retention gate missing' USING ERRCODE = '55000';
            END IF;
            as_of := clock_timestamp();
            IF p_expire THEN
                cutoff := as_of - interval '90 days';
                -- A fact's occurrence can predate its visibility proof, so
                -- deleting an old candidate can change a still-retained cohort.
                SELECT date_trunc('day', max(signup.occurred_at)) + interval '1 day' INTO d7_affected
                FROM public.business_events AS ready
                JOIN public.business_events AS signup
                  ON signup.semantic_key = 'v1:registration_completed:' || ready.subject_id::text || ':-'
                 AND signup.entity_id = ready.subject_id AND signup.event_type = 'registration_completed'
                WHERE ready.event_type = 'basic_report_ready' AND ready.product = 'self'
                  AND ready.semantic_key = 'v1:basic_report_ready:' || ready.entity_id::text || ':-'
                  AND ready.occurred_at <= cutoff AND signup.occurred_at > cutoff;
                DELETE FROM public.e23_erasure_fences WHERE expires_at <= as_of;
            ELSIF EXISTS (SELECT FROM public.users WHERE id = p_owner) THEN
                INSERT INTO public.e23_erasure_fences AS f (owner_digest, expires_at)
                    VALUES (sha256(uuid_send(p_owner)), as_of + interval '90 days')
                    ON CONFLICT (owner_digest) DO UPDATE SET expires_at = excluded.expires_at
                    WHERE f.expires_at <= as_of;
            END IF;

            -- A dependent INSERT needs FK KEY SHARE. Win or wait for it here,
            -- before refreshing the snapshots that delete the FK dependents.
            PERFORM FROM public.business_events AS e
            WHERE e.id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff))
            ORDER BY e.id FOR UPDATE;

            -- Keep the unattributable legacy portion of any bucket unchanged.
            -- Delete the proof with its event via the foreign key below.
            MERGE INTO public.business_daily_counts AS d USING (
                SELECT (timezone('Europe/Moscow', e.occurred_at))::date AS business_date,
                       e.event_type, e.mode, coalesce(e.product, '') AS product, count(*) AS removed
                FROM public.business_events AS e
                JOIN public.business_daily_count_contributions AS c ON c.event_id = e.id
                WHERE e.id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff))
                GROUP BY 1, 2, 3, 4
            ) AS g ON (d.business_date, d.event_type, d.mode, d.product)
                    = (g.business_date, g.event_type, g.mode, g.product)
            WHEN MATCHED AND d.event_count = g.removed THEN DELETE
            WHEN MATCHED THEN UPDATE SET event_count = d.event_count - g.removed;
            GET DIAGNOSTICS daily_changed = ROW_COUNT;

            DELETE FROM public.business_event_outbox
            WHERE event_id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff));
            GET DIAGNOSTICS outbox_removed = ROW_COUNT;
            DELETE FROM public.business_self_readiness_evidence
            WHERE owner_id = p_owner OR event_id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff));
            GET DIAGNOSTICS readiness_removed = ROW_COUNT;
            DELETE FROM public.analytics_yandex_conversion_exports
            WHERE event_id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff));
            GET DIAGNOSTICS conversions_removed = ROW_COUNT;
            DELETE FROM public.business_events
            WHERE id IN (SELECT public.e23_retention_event_ids(p_owner, cutoff));
            GET DIAGNOSTICS events_removed = ROW_COUNT;

            DELETE FROM public.analytics_attributions
            WHERE owner_id = p_owner OR (p_expire AND (expires_at <= as_of OR captured_at <= cutoff));
            GET DIAGNOSTICS attributions_removed = ROW_COUNT;

            -- No owner can be inferred for an orphan; only its age is actionable.
            IF p_expire THEN
                DELETE FROM public.business_child_usage_projection WHERE segment_created_at <= cutoff;
            ELSE
                DELETE FROM public.business_child_usage_projection AS u
                USING public.e23_child_usage_lineage AS l
                WHERE l.owner_id = p_owner AND l.segment_id = u.segment_id;
            END IF;
            GET DIAGNOSTICS child_removed = ROW_COUNT;
            IF p_expire THEN
                -- Random attempt IDs have no authenticated account linkage.
                DELETE FROM public.business_transport_usage WHERE occurred_at <= cutoff;
                GET DIAGNOSTICS transport_removed = ROW_COUNT;
            END IF;
            UPDATE public.e23_retention_gate
                SET deleting = false, expired_through = greatest(expired_through, cutoff),
                    d7_affected_before = greatest(d7_affected_before, d7_affected)
                WHERE singleton;
            RETURN jsonb_build_object(
                'business_events', events_removed,
                'business_event_outbox', outbox_removed,
                'business_self_readiness_evidence', readiness_removed,
                'analytics_yandex_conversion_exports', conversions_removed,
                'analytics_attributions', attributions_removed,
                'business_daily_counts', daily_changed,
                'business_child_usage_projection', child_removed,
                'business_transport_usage', transport_removed
            );
        END;
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_remove_analytics(uuid,boolean) FROM PUBLIC",
        """
        CREATE FUNCTION public.e23_expire_analytics() RETURNS jsonb
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT public.e23_remove_analytics(NULL, true)
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_expire_analytics() FROM PUBLIC",
        """
        CREATE FUNCTION public.e23_erase_analytics(p_owner uuid) RETURNS jsonb
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT public.e23_remove_analytics(p_owner, false)
        $$
    """,
        "REVOKE ALL ON FUNCTION public.e23_erase_analytics(uuid) FROM PUBLIC",
    )


def downgrade() -> None:
    _ddl(
        "SELECT pg_advisory_xact_lock(2307, 1)",
        "LOCK TABLE public.e23_retention_gate IN ACCESS EXCLUSIVE MODE",
        "LOCK TABLE public.business_daily_count_contributions IN ACCESS EXCLUSIVE MODE",
        """
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.e23_retention_gate WHERE used) THEN
                RAISE EXCEPTION 'refusing downgrade: E23 retention or erasure has run';
            END IF;
            IF EXISTS (SELECT FROM public.business_daily_count_contributions) THEN
                RAISE EXCEPTION 'refusing downgrade: E23 daily contribution provenance exists';
            END IF;
        END $$
    """,
        "DROP FUNCTION public.e23_erase_analytics(uuid)",
        "DROP FUNCTION public.e23_expire_analytics()",
        "DROP FUNCTION public.e23_remove_analytics(uuid,boolean)",
        "DROP FUNCTION public.e23_retention_event_ids(uuid,timestamptz)",
        "DROP TRIGGER e23_child_usage_capture_lineage ON public.business_child_usage_projection",
        "DROP TRIGGER e23_attribution_analytics_owner ON public.analytics_attributions",
        "DROP TRIGGER e23_events_analytics_owner ON public.business_events",
        "DROP TRIGGER e23_child_usage_lock_insert ON public.business_child_usage_projection",
        "DROP TRIGGER e23_attribution_lock_insert ON public.analytics_attributions",
        "DROP TRIGGER e23_events_lock_insert ON public.business_events",
        "DROP FUNCTION public.e23_capture_child_usage_lineage()",
        "DROP FUNCTION public.e23_guard_analytics_owner()",
        "DROP FUNCTION public.e23_check_analytics_owner(uuid)",
        "DROP FUNCTION public.e23_lock_analytics_insert()",
        "DROP INDEX public.e23_self_readiness_owner_idx",
        "DROP INDEX public.e23_events_account_entity_idx",
        "DROP INDEX public.e23_events_subject_idx",
        "DROP TABLE public.e23_child_usage_lineage, public.e23_erasure_fences",
        "DROP TABLE public.business_daily_count_contributions",
    )
    _guard_functions(retention=False)
    op.execute("DROP VIEW public.e23_retention_coverage")
    op.execute("DROP TABLE public.e23_retention_gate")
