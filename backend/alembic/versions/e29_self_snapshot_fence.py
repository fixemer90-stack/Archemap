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
            profile_updated timestamptz;
        BEGIN
            PERFORM 1 FROM users WHERE id = NEW.user_id FOR NO KEY UPDATE;
            SELECT updated_at INTO profile_updated FROM person_profiles
                WHERE id = NEW.profile_id AND user_id = NEW.user_id
                FOR NO KEY UPDATE;
            SELECT max(created_at) INTO previous FROM self_v3_snapshots
                WHERE profile_id = NEW.profile_id AND user_id = NEW.user_id;
            -- now() is the transaction start. Also handle ties, clock rollback
            -- and multiple snapshots flushed by the same transaction.
            NEW.created_at := greatest(clock_timestamp(), profile_updated, previous + interval '1 microsecond');
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER e29_snapshot_fence BEFORE INSERT ON self_v3_snapshots
        FOR EACH ROW EXECUTE FUNCTION e29_order_snapshot()
    """)
    # UPDATE already holds the profile row lock. Do not acquire the owner in reverse order.
    op.execute("""
        CREATE FUNCTION e29_order_profile_update() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            previous timestamptz;
        BEGIN
            SELECT max(created_at) INTO previous FROM self_v3_snapshots
                WHERE profile_id = OLD.id AND user_id = OLD.user_id;
            -- The writer may have started before the snapshot. Equality would still
            -- qualify that snapshot for publication, so advance strictly past it.
            IF previous IS NOT NULL THEN
                NEW.updated_at := greatest(NEW.updated_at, clock_timestamp(), previous + interval '1 microsecond');
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER e29_profile_fence BEFORE UPDATE ON person_profiles
        FOR EACH ROW EXECUTE FUNCTION e29_order_profile_update()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER e29_profile_fence ON person_profiles")
    op.execute("DROP FUNCTION e29_order_profile_update()")
    op.execute("DROP TRIGGER e29_snapshot_fence ON self_v3_snapshots")
    op.execute("DROP FUNCTION e29_order_snapshot()")
