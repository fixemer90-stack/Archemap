"""Persist additional ordinary Child report request keys without creating jobs."""

import sqlalchemy as sa
from alembic import op

revision: str = "e22r050001"
down_revision: str = "e23s11a001"
branch_labels = None
depends_on = None

_TABLE = "child_generation_request_aliases"
_GENERATIONS = "child_generations"
_OWNER_GENERATION = "uq_child_generations_owner_generation"


def upgrade() -> None:
    op.create_unique_constraint(_OWNER_GENERATION, _GENERATIONS, ["owner_user_id", "generation_id"])
    op.create_table(
        _TABLE,
        sa.Column("owner_user_id", sa.Uuid(), primary_key=True),
        sa.Column("idempotency_key_hash", sa.String(64), primary_key=True),
        sa.Column("generation_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "generation_id"],
            ["child_generations.owner_user_id", "child_generations.generation_id"],
            name="fk_child_generation_request_aliases_owner_generation",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_child_generation_request_aliases_generation", _TABLE, ["owner_user_id", "generation_id"])


def downgrade() -> None:
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM child_generation_request_aliases) THEN
                RAISE EXCEPTION 'Refusing lossy downgrade: Child request replay keys would be lost';
            END IF;
        END $$
    """)
    op.drop_table(_TABLE)
    op.drop_constraint(_OWNER_GENERATION, _GENERATIONS, type_="unique")
