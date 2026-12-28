"""Private research checkpoint for five-author editions."""

# ruff: noqa: E501
from alembic import op

revision = "e30s010002"
down_revision = "e30s010001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE self_v3_research (
            attempt_id UUID NOT NULL,
            stage VARCHAR(32) NOT NULL,
            attempt_status VARCHAR(32) NOT NULL,
            chapter_key VARCHAR(80) NOT NULL,
            scope VARCHAR(16) NOT NULL,
            portrait TEXT NOT NULL,
            edition_id UUID NOT NULL,
            user_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (edition_id),
            FOREIGN KEY(attempt_id, edition_id, profile_id, user_id, stage, chapter_key, attempt_status) REFERENCES self_v3_attempts (id, edition_id, profile_id, user_id, stage, chapter_key, status) ON DELETE CASCADE,
            CHECK (stage='chapter' AND attempt_status='succeeded' AND chapter_key='research')
        )
    """)
    op.create_index("ix_self_v3_research_attempt_id", "self_v3_research", ["attempt_id"])
    op.execute(
        "CREATE TRIGGER e29_history BEFORE UPDATE OR DELETE ON self_v3_research FOR EACH ROW EXECUTE FUNCTION e29_protect_history()"
    )


def downgrade() -> None:
    op.execute("LOCK TABLE self_v3_research IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """DO $$ BEGIN IF EXISTS (SELECT 1 FROM self_v3_research) THEN RAISE EXCEPTION 'Refusing lossy downgrade: Self research exists'; END IF; END $$"""
    )
    op.drop_table("self_v3_research")
