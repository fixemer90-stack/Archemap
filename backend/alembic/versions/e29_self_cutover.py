"""One-way Self generation cutover. No changes to historical reports."""

from alembic import op

revision = "e29s140001"
down_revision = "e29s090001"
branch_labels = None
depends_on = None


_V2_TABLES = (
    "astrotype_v2_natal_reports",
    "astrotype_v2_report_segment_generations",
    "astrotype_v2_natal_report_generations",
    "profile_active_natal_reports",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE self_generation_control (
            singleton boolean PRIMARY KEY CHECK (singleton),
            mode text NOT NULL CHECK (mode IN ('legacy','draining','v3_only','paused')),
            epoch integer NOT NULL CHECK (epoch >= 0)
        )
    """)
    op.execute("INSERT INTO self_generation_control VALUES (true, 'legacy', 0)")
    op.execute("""
        CREATE FUNCTION e29_transition() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP <> 'UPDATE' OR NEW.epoch <> OLD.epoch + 1 OR
                (OLD.mode, NEW.mode) NOT IN (('legacy','draining'), ('draining','v3_only'),
                                             ('v3_only','paused'), ('paused','v3_only')) THEN
                RAISE EXCEPTION 'invalid_self_transition';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""CREATE TRIGGER self_transition BEFORE UPDATE OR DELETE ON self_generation_control
                  FOR EACH ROW EXECUTE FUNCTION e29_transition()""")
    op.execute("""CREATE TRIGGER self_no_reset BEFORE TRUNCATE ON self_generation_control
                  FOR EACH STATEMENT EXECUTE FUNCTION e29_transition()""")

    # Even a stale writer that loaded a candidate before the barrier cannot
    # publish, amend a historical segment, or move the legacy active pointer.
    op.execute("""
        CREATE FUNCTION e29_guard_v2() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (SELECT mode FROM self_generation_control WHERE singleton FOR SHARE) IS DISTINCT FROM 'legacy' THEN
                RAISE EXCEPTION 'self_v2_retired';
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in _V2_TABLES:
        op.execute(
            f"CREATE TRIGGER self_v2_guard BEFORE INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION e29_guard_v2()"
        )


def downgrade() -> None:
    op.execute("LOCK TABLE self_generation_control IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
        IF NOT EXISTS (SELECT FROM self_generation_control WHERE mode = 'legacy' AND epoch = 0) THEN
            RAISE EXCEPTION 'self_cutover_irreversible';
        END IF;
    END $$""")
    for table in _V2_TABLES:
        op.execute(f"DROP TRIGGER self_v2_guard ON {table}")
    op.execute("DROP FUNCTION e29_guard_v2()")
    op.execute("DROP TABLE self_generation_control")
    op.execute("DROP FUNCTION e29_transition()")
