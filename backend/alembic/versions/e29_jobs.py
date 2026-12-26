"""Self V3 owner quota and durable delivery intent."""

from alembic import op

revision = "e29s080001"
down_revision = "e29s060001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE self_v3_quota_debits (
        id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        request_id UUID NOT NULL,
        edition_id UUID NOT NULL UNIQUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (user_id, request_id),
        UNIQUE (edition_id, user_id)
    )""")
    op.execute("""CREATE TABLE self_v3_jobs (
        id UUID PRIMARY KEY,
        edition_id UUID NOT NULL UNIQUE,
        profile_id UUID NOT NULL,
        user_id UUID NOT NULL,
        policy JSONB NOT NULL,
        deadline TIMESTAMPTZ NOT NULL,
        stop_reason TEXT,
        dispatch_token UUID,
        dispatch_until TIMESTAMPTZ,
        dispatched_at TIMESTAMPTZ,
        CHECK ((dispatch_token IS NULL) = (dispatch_until IS NULL)
               AND (dispatch_token IS NULL OR dispatched_at IS NULL)),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        FOREIGN KEY (edition_id, profile_id, user_id)
            REFERENCES self_v3_editions(id, profile_id, user_id) ON DELETE CASCADE,
        FOREIGN KEY (edition_id, user_id) REFERENCES self_v3_quota_debits(edition_id, user_id) ON DELETE CASCADE
    )""")
    op.create_index("ix_self_v3_jobs_dispatch", "self_v3_jobs", ["dispatched_at", "stop_reason", "updated_at", "id"])


def downgrade() -> None:
    op.execute("LOCK TABLE self_v3_quota_debits, self_v3_jobs IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM self_v3_quota_debits) THEN
            RAISE EXCEPTION 'self_v3_quota_in_use';
        END IF;
    END $$""")
    op.drop_table("self_v3_jobs")
    op.drop_table("self_v3_quota_debits")
