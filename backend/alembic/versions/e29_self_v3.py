"""Add private Self V3 editions alongside legacy reports."""

# ruff: noqa: E501
from alembic import op

revision = "e29s040001"
down_revision = "e27s080001"
branch_labels = None
depends_on = None

_TABLES = (
    "self_v3_snapshots",
    "self_v3_editions",
    "self_v3_attempts",
    "self_v3_publications",
    "self_v3_active",
    "self_v3_chapters",
)


def upgrade() -> None:
    op.execute("""
        CREATE UNIQUE INDEX uq_e29_profile_owner ON person_profiles (id, user_id)
    """)
    op.execute("""
        CREATE TABLE self_v3_snapshots (
            source_revision VARCHAR(128) NOT NULL,
            engine_version VARCHAR(128) NOT NULL,
            rules_version VARCHAR(128) NOT NULL,
            chart JSONB NOT NULL,
            facts JSONB NOT NULL,
            limitations JSONB NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(profile_id, user_id) REFERENCES person_profiles (id, user_id) ON DELETE CASCADE,
            UNIQUE (id, profile_id, user_id),
            CHECK (jsonb_typeof(chart)='object' AND jsonb_typeof(facts)='object' AND jsonb_typeof(limitations)='array')
        )
    """)
    op.execute("""
        CREATE INDEX ix_e29_snapshots_owner ON self_v3_snapshots (profile_id, user_id)
    """)
    op.execute("""
        CREATE TABLE self_v3_editions (
            snapshot_id UUID NOT NULL,
            request_id UUID NOT NULL,
            version INTEGER NOT NULL,
            narrative_version VARCHAR(32) NOT NULL,
            plan_version VARCHAR(128) NOT NULL,
            plan JSONB NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(snapshot_id, profile_id, user_id) REFERENCES self_v3_snapshots (id, profile_id, user_id) ON DELETE CASCADE,
            UNIQUE (id, profile_id, user_id),
            UNIQUE (profile_id, version),
            UNIQUE (profile_id, request_id),
            CHECK (version > 0 AND narrative_version = 'self_v3'),
            CHECK (jsonb_typeof(plan)='array' AND jsonb_array_length(plan)>0)
        )
    """)
    op.execute("""
        CREATE INDEX ix_self_v3_editions_snapshot_id ON self_v3_editions (snapshot_id)
    """)
    op.execute("""
        CREATE TABLE self_v3_attempts (
            stage VARCHAR(32) NOT NULL,
            chapter_key VARCHAR(80) NOT NULL,
            number INTEGER NOT NULL,
            status VARCHAR(32) NOT NULL,
            lease_token UUID,
            lease_until TIMESTAMP WITH TIME ZONE,
            intent_at TIMESTAMP WITH TIME ZONE,
            error_code VARCHAR(80),
            usage JSONB,
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(edition_id, profile_id, user_id) REFERENCES self_v3_editions (id, profile_id, user_id) ON DELETE CASCADE,
            CONSTRAINT uq_e29_attempt_number UNIQUE (edition_id, stage, chapter_key, number),
            CONSTRAINT uq_e29_attempt_scope UNIQUE (id, edition_id, profile_id, user_id, stage, chapter_key, status),
            CHECK (number>0 AND ((stage='chapter' AND btrim(chapter_key)<>'') OR (stage='synthesis' AND chapter_key=''))),
            CHECK (status IN ('pending','running','succeeded','failed','unknown','cancelled'))
        )
    """)
    op.execute("""
        CREATE TABLE self_v3_publications (
            result JSONB NOT NULL,
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(edition_id, profile_id, user_id) REFERENCES self_v3_editions (id, profile_id, user_id) ON DELETE CASCADE,
            UNIQUE (edition_id),
            UNIQUE (edition_id, profile_id, user_id)
        )
    """)
    op.execute("""
        CREATE TABLE self_v3_active (
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (profile_id),
            FOREIGN KEY(edition_id, profile_id, user_id) REFERENCES self_v3_publications (edition_id, profile_id, user_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE self_v3_chapters (
            attempt_id UUID NOT NULL,
            stage VARCHAR(32) NOT NULL,
            attempt_status VARCHAR(32) NOT NULL,
            chapter_key VARCHAR(80) NOT NULL,
            body TEXT NOT NULL,
            provenance JSONB NOT NULL,
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (edition_id, chapter_key),
            FOREIGN KEY(attempt_id, edition_id, profile_id, user_id, stage, chapter_key, attempt_status) REFERENCES self_v3_attempts (id, edition_id, profile_id, user_id, stage, chapter_key, status) ON DELETE CASCADE,
            CHECK (stage='chapter' AND attempt_status='succeeded' AND btrim(body)<>'')
        )
    """)
    op.execute("""
        CREATE INDEX ix_self_v3_chapters_attempt_id ON self_v3_chapters (attempt_id)
    """)

    op.execute("""
        CREATE FUNCTION e29_protect_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='DELETE' THEN
                IF NOT EXISTS (SELECT 1 FROM person_profiles WHERE id=OLD.profile_id) THEN
                    RETURN OLD;
                END IF;
            ELSIF TG_TABLE_NAME='self_v3_attempts' THEN
                IF (NEW.id,NEW.edition_id,NEW.profile_id,NEW.user_id,NEW.chapter_key,NEW.stage,NEW.number)
                   IS NOT DISTINCT FROM (OLD.id,OLD.edition_id,OLD.profile_id,OLD.user_id,OLD.chapter_key,OLD.stage,OLD.number) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'immutable_self_v3_history' USING ERRCODE='23514';
        END $$
    """)
    for table in _TABLES:
        if table != "self_v3_active":
            op.execute(
                f"CREATE TRIGGER e29_history BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION e29_protect_history()"
            )


def downgrade() -> None:
    # Check every table under one transaction-wide write fence, also for offline SQL.
    op.execute("LOCK TABLE " + ", ".join(_TABLES) + " IN ACCESS EXCLUSIVE MODE")
    for table in _TABLES:
        op.execute(f"""
            DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM {table}) THEN
                    RAISE EXCEPTION 'Refusing lossy downgrade: Self V3 table {table} is populated';
                END IF;
            END $$
        """)  # noqa: S608
    for table in reversed(_TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION e29_protect_history()")
    op.drop_index("uq_e29_profile_owner", table_name="person_profiles")
