"""Allow an immutable revision to reference exactly one legacy generation or Self V3 job."""

from alembic import op

revision = "e29s140002"
down_revision = "e29s140001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE profile_birth_data_revisions
        ALTER COLUMN generation_id DROP NOT NULL,
        ADD COLUMN self_job_id uuid REFERENCES self_v3_jobs(id) ON DELETE RESTRICT,
        ADD CONSTRAINT uq_birth_revision_self_job UNIQUE (self_job_id),
        ADD CONSTRAINT ck_birth_revision_one_generation CHECK ((generation_id IS NULL) <> (self_job_id IS NULL))
    """)
    op.execute("""CREATE FUNCTION e29_birth_job_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.self_job_id IS DISTINCT FROM OLD.self_job_id THEN
                RAISE EXCEPTION 'immutable_birth_job';
            END IF;
            IF NEW.self_job_id IS NOT NULL AND NOT EXISTS (
                SELECT FROM self_v3_jobs WHERE id = NEW.self_job_id
                AND profile_id = NEW.profile_id AND user_id = NEW.user_id
            ) THEN RAISE EXCEPTION 'invalid_birth_job'; END IF;
            RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER birth_job_guard BEFORE INSERT OR UPDATE OF self_job_id
        ON profile_birth_data_revisions FOR EACH ROW EXECUTE FUNCTION e29_birth_job_guard()""")


def downgrade() -> None:
    # Refuse to detach an accepted V3 revision. PostgreSQL checks this before any destructive DDL.
    op.execute("ALTER TABLE profile_birth_data_revisions ALTER COLUMN generation_id SET NOT NULL")
    op.execute("DROP TRIGGER birth_job_guard ON profile_birth_data_revisions")
    op.execute("DROP FUNCTION e29_birth_job_guard()")
    op.execute("ALTER TABLE profile_birth_data_revisions DROP COLUMN self_job_id")
