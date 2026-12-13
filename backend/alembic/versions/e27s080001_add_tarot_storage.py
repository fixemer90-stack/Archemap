"""Add the E27 owned reading graph; do not modify existing product tables."""

from alembic import op

revision: str = "e27s080001"
down_revision: str = "e22r050001"
branch_labels = None
depends_on = None


# Frozen PostgreSQL DDL; do not import mutable application metadata here.
def upgrade() -> None:
    op.execute("""
        CREATE TABLE tarot_readings (
            id UUID NOT NULL,
            user_id UUID NOT NULL,
            kind TEXT NOT NULL,
            day_msk DATE NOT NULL,
            spread TEXT NOT NULL,
            question TEXT,
            question_digest BYTEA,
            deck_version TEXT NOT NULL,
            draw_version TEXT NOT NULL,
            cards JSONB NOT NULL,
            natal JSONB NOT NULL,
            context_version TEXT NOT NULL,
            guidebook_version TEXT NOT NULL,
            resource_sha256 VARCHAR(64) NOT NULL,
            prompt_version TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            input_digest BYTEA NOT NULL,
            state TEXT NOT NULL,
            active_no INTEGER NOT NULL,
            body TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_tarot_readings_daily_slot UNIQUE (user_id, kind, day_msk),
            CONSTRAINT uq_tarot_readings_owner_id UNIQUE (user_id, id),
            CONSTRAINT ck_tarot_readings_kind_spread_question CHECK (
                (kind = 'daily' AND spread = 'daily' AND question IS NULL AND question_digest IS NULL) OR
                (kind = 'question' AND spread IN ('single', 'situation', 'relationship')
                    AND question IS NOT NULL AND question ~ '[^[:space:]]'
                    AND question_digest IS NOT NULL AND octet_length(question_digest) = 32)),
            CONSTRAINT ck_tarot_readings_cards_shape CHECK (
                CASE WHEN jsonb_typeof(cards) = 'array' THEN jsonb_array_length(cards) =
                    CASE WHEN spread IN ('single', 'daily') THEN 1 ELSE 3 END ELSE false END),
            CONSTRAINT ck_tarot_readings_state_body CHECK (
                state IN ('queued', 'running', 'ready', 'failed') AND
                ((state = 'ready' AND body IS NOT NULL AND body ~ '[^[:space:]]') OR
                    (state <> 'ready' AND body IS NULL))),
            CONSTRAINT ck_tarot_readings_active_no CHECK (active_no > 0),
            CONSTRAINT ck_tarot_readings_input_digest CHECK (octet_length(input_digest) = 32),
            FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
        )
        """)
    op.execute("""
        CREATE TABLE tarot_attempts (
            id UUID NOT NULL,
            reading_id UUID NOT NULL,
            no INTEGER NOT NULL,
            state TEXT NOT NULL,
            next_enqueue_at TIMESTAMP WITH TIME ZONE NOT NULL,
            lease_token UUID,
            lease_until TIMESTAMP WITH TIME ZONE,
            dispatch_at TIMESTAMP WITH TIME ZONE,
            finished_at TIMESTAMP WITH TIME ZONE,
            error_code TEXT,
            input_digest BYTEA NOT NULL,
            usage JSONB,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_tarot_attempts_reading_no UNIQUE (reading_id, no),
            CONSTRAINT ck_tarot_attempts_no CHECK (no > 0),
            CONSTRAINT ck_tarot_attempts_state CHECK (state IN ('queued', 'running', 'ready', 'failed')),
            CONSTRAINT ck_tarot_attempts_input_digest CHECK (octet_length(input_digest) = 32),
            FOREIGN KEY(reading_id) REFERENCES tarot_readings (id) ON DELETE CASCADE
        )
        """)
    op.execute("""
        CREATE TABLE tarot_requests (
            user_id UUID NOT NULL,
            request_key UUID NOT NULL,
            operation TEXT NOT NULL,
            payload_digest BYTEA NOT NULL,
            reading_id UUID NOT NULL,
            accepted_no INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (user_id, request_key),
            CONSTRAINT fk_tarot_requests_owner_reading FOREIGN KEY(user_id, reading_id)
                REFERENCES tarot_readings (user_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_tarot_requests_operation CHECK (operation IN ('question', 'daily', 'retry')),
            CONSTRAINT ck_tarot_requests_accepted_no CHECK (accepted_no > 0),
            CONSTRAINT ck_tarot_requests_payload_digest CHECK (octet_length(payload_digest) = 32)
        )
        """)
    op.execute("""
        CREATE TABLE tarot_journal (
            reading_id UUID NOT NULL,
            note TEXT,
            favorite BOOLEAN DEFAULT false NOT NULL,
            revision INTEGER DEFAULT 1 NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (reading_id),
            CONSTRAINT ck_tarot_journal_revision CHECK (revision > 0),
            FOREIGN KEY(reading_id) REFERENCES tarot_readings (id) ON DELETE CASCADE
        )
        """)
    op.execute("""
        CREATE TABLE tarot_contexts (
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            source_digest BYTEA NOT NULL,
            source_key_version TEXT NOT NULL,
            engine_version TEXT NOT NULL,
            natal JSONB NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (user_id, profile_id),
            CONSTRAINT ck_tarot_contexts_source_digest CHECK (octet_length(source_digest) = 32),
            FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY(profile_id) REFERENCES person_profiles (id) ON DELETE CASCADE
        )
        """)
    op.execute(
        "CREATE INDEX ix_tarot_readings_exact_question ON tarot_readings (user_id, question_digest, "
        "created_at DESC, id DESC) WHERE kind = 'question'"
    )
    op.execute("CREATE INDEX ix_tarot_readings_history ON tarot_readings (user_id, created_at DESC, id DESC)")
    op.execute("CREATE INDEX ix_tarot_attempts_enqueue ON tarot_attempts (state, next_enqueue_at)")
    op.execute("CREATE INDEX ix_tarot_attempts_lease ON tarot_attempts (state, lease_until)")
    op.execute(
        "CREATE UNIQUE INDEX uq_tarot_attempts_active ON tarot_attempts (reading_id) WHERE state IN "
        "('queued', 'running')"
    )
    op.execute("CREATE INDEX ix_tarot_requests_owner_reading ON tarot_requests (user_id, reading_id)")
    op.execute("CREATE INDEX ix_tarot_contexts_profile ON tarot_contexts (profile_id)")
    op.execute(
        "ALTER TABLE tarot_readings ADD CONSTRAINT fk_tarot_readings_active_attempt FOREIGN KEY(id, "
        "active_no) REFERENCES tarot_attempts (reading_id, no) DEFERRABLE INITIALLY DEFERRED"
    )


def downgrade() -> None:
    # Hold the same transactional lock through the check and DDL: no reader
    # or writer can sneak a row in between the emptiness check and the drop.
    op.execute(
        "LOCK TABLE tarot_readings, tarot_attempts, tarot_requests, tarot_journal, tarot_contexts "
        "IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM tarot_readings)
                OR EXISTS (SELECT 1 FROM tarot_attempts)
                OR EXISTS (SELECT 1 FROM tarot_requests)
                OR EXISTS (SELECT 1 FROM tarot_journal)
                OR EXISTS (SELECT 1 FROM tarot_contexts)
            THEN
                RAISE EXCEPTION 'Refusing lossy downgrade: E27 storage is not empty';
            END IF;
        END $$
        """)
    op.drop_constraint("fk_tarot_readings_active_attempt", "tarot_readings", type_="foreignkey")
    for table in ("tarot_contexts", "tarot_journal", "tarot_requests", "tarot_attempts", "tarot_readings"):
        op.drop_table(table)
