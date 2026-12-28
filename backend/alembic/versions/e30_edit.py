"""Private, single-intent editorial decisions for opt-in Self jobs."""

from alembic import op

revision = "e30s010001"
down_revision = "e29s140002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE self_v3_edits (
        id uuid PRIMARY KEY,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        edition_id uuid NOT NULL UNIQUE, profile_id uuid NOT NULL, user_id uuid NOT NULL, snapshot_id uuid NOT NULL,
        digest text NOT NULL, version text NOT NULL, status text NOT NULL, token uuid,
        intent_at timestamptz, expires timestamptz, finished_at timestamptz, usage jsonb, patch jsonb, bodies jsonb,
        reason text, FOREIGN KEY (edition_id,profile_id,user_id)
        REFERENCES self_v3_editions(id,profile_id,user_id) ON DELETE CASCADE,
        CHECK (status IN ('pending','sent','accepted','failed','unknown','rejected')),
        CHECK ((status='accepted') = (patch IS NOT NULL AND bodies IS NOT NULL))
    )""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        LOCK TABLE self_v3_edits IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (SELECT FROM self_v3_edits) THEN RAISE EXCEPTION 'editorial_records_exist'; END IF;
    END $$""")
    op.drop_table("self_v3_edits")
