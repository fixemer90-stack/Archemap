"""Order immutable snapshots under the same owner/profile locks as admission."""

from alembic import op

revision = "e29s090001"
down_revision = "e29s080001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Enforce the fence even for direct SQL and ORM flushes before admission.
    # Take the owner first: this transaction may subsequently reserve quota.
    op.execute("""
        CREATE FUNCTION e29_order_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            previous timestamptz;
        BEGIN
            PERFORM 1 FROM users WHERE id = NEW.user_id FOR NO KEY UPDATE;
            PERFORM 1 FROM person_profiles WHERE id = NEW.profile_id AND user_id = NEW.user_id
                FOR NO KEY UPDATE;
            SELECT max(created_at) INTO previous FROM self_v3_snapshots
                WHERE profile_id = NEW.profile_id AND user_id = NEW.user_id;
            -- now() is the transaction start. Also handle ties, clock rollback
            -- and multiple snapshots flushed by the same transaction.
            NEW.created_at := greatest(clock_timestamp(), previous + interval '1 microsecond');
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER e29_snapshot_fence BEFORE INSERT ON self_v3_snapshots
        FOR EACH ROW EXECUTE FUNCTION e29_order_snapshot()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER e29_snapshot_fence ON self_v3_snapshots")
    op.execute("DROP FUNCTION e29_order_snapshot()")
