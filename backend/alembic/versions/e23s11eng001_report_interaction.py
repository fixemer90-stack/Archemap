"""Allow bounded report interaction facts without rewriting existing rows."""

from alembic import op

revision = "e23s11eng001"
down_revision = "e23ret001"
branch_labels = None
depends_on = None

_BASE_TYPES = (
    "'registration_completed', 'account_verified', 'basic_report_ready', "
    "'checkout_created', 'payment_confirmed', 'refund_confirmed', 'subscription_period_started', "
    "'renewal_confirmed', 'renewal_canceled', 'report_requested', 'report_ready', 'report_partial', "
    "'report_failed', 'report_opened', 'provider_usage_observed'"
)


def upgrade() -> None:
    op.drop_constraint("ck_business_events_type", "business_events", type_="check")
    op.create_check_constraint(
        "ck_business_events_type", "business_events", f"event_type IN ({_BASE_TYPES}, 'report_interaction')"
    )
    op.create_check_constraint(
        "ck_business_events_reader_action",
        "business_events",
        "event_type <> 'report_interaction' OR ((subject_id IS NOT NULL AND source_id IS NULL "
        "AND mode = 'unknown' AND product IN ('self', 'career', 'child') "
        'AND details = \'{"reader_action": "toc_click"}\'::jsonb) IS TRUE)',
    )


def downgrade() -> None:
    op.execute("LOCK TABLE business_events IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM business_events WHERE event_type = 'report_interaction') THEN
                RAISE EXCEPTION 'refusing downgrade: report interaction facts exist';
            END IF;
        END $$
    """)
    op.drop_constraint("ck_business_events_reader_action", "business_events", type_="check")
    op.drop_constraint("ck_business_events_type", "business_events", type_="check")
    op.create_check_constraint("ck_business_events_type", "business_events", f"event_type IN ({_BASE_TYPES})")
