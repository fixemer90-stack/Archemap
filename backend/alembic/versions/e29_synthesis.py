"""Private accepted synthesis and frozen plan."""

# ruff: noqa: E501
from alembic import op

revision = "e29s060001"
down_revision = "e29s040001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE self_v3_syntheses (
            attempt_id UUID NOT NULL,
            stage VARCHAR(32) NOT NULL,
            attempt_status VARCHAR(32) NOT NULL,
            chapter_key VARCHAR(80) NOT NULL,
            scope VARCHAR(16) NOT NULL,
            synthesis JSONB NOT NULL,
            outline JSONB NOT NULL,
            references_map JSONB NOT NULL,
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (edition_id),
            FOREIGN KEY(attempt_id, edition_id, profile_id, user_id, stage, chapter_key, attempt_status) REFERENCES self_v3_attempts (id, edition_id, profile_id, user_id, stage, chapter_key, status) ON DELETE CASCADE,
            CHECK (stage='synthesis' AND attempt_status='succeeded' AND chapter_key='')
        )
    """)
    op.create_index("ix_self_v3_syntheses_attempt_id", "self_v3_syntheses", ["attempt_id"])
    op.execute(
        "CREATE TRIGGER e29_history BEFORE UPDATE OR DELETE ON self_v3_syntheses FOR EACH ROW EXECUTE FUNCTION e29_protect_history()"
    )


def downgrade() -> None:
    op.execute("LOCK TABLE self_v3_syntheses IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """DO $$ BEGIN IF EXISTS (SELECT 1 FROM self_v3_syntheses) THEN RAISE EXCEPTION 'Refusing lossy downgrade: Self V3 synthesis exists'; END IF; END $$"""
    )
    op.drop_table("self_v3_syntheses")
