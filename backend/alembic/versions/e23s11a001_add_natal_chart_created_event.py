"""Allow the internal Self natal-chart creation fact; do not backfill."""

from alembic import op

revision: str = "e23s11a001"
down_revision: str = "e23s11eng001"
branch_labels = None
depends_on = None

_TABLE = "business_events"
_TYPE = "ck_business_events_type"
_SHAPE = "ck_business_events_natal_chart_created"
_PREVIOUS_TYPES = (
    "'registration_completed', 'account_verified', 'basic_report_ready', "
    "'checkout_created', 'payment_confirmed', 'refund_confirmed', 'subscription_period_started', "
    "'renewal_confirmed', 'renewal_canceled', 'report_requested', 'report_ready', 'report_partial', "
    "'report_failed', 'report_opened', 'provider_usage_observed', 'report_interaction'"
)


def upgrade() -> None:
    op.drop_constraint(_TYPE, _TABLE, type_="check")
    op.create_check_constraint(_TYPE, _TABLE, f"event_type IN ({_PREVIOUS_TYPES}, 'natal_chart_created')")
    op.create_check_constraint(
        _SHAPE,
        _TABLE,
        "event_type <> 'natal_chart_created' OR (subject_id IS NOT NULL AND source_id IS NULL "
        "AND product IS NOT DISTINCT FROM 'self' AND mode = 'unknown' AND details = '{}'::jsonb "
        "AND semantic_key = 'v1:natal_chart_created:' || entity_id::text || ':-')",
    )


def downgrade() -> None:
    op.execute("LOCK TABLE business_events IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM business_events WHERE event_type = 'natal_chart_created') THEN
                RAISE EXCEPTION 'keep retained natal-chart creation facts';
            END IF;
        END $$
    """)
    op.drop_constraint(_SHAPE, _TABLE, type_="check")
    op.drop_constraint(_TYPE, _TABLE, type_="check")
    op.create_check_constraint(_TYPE, _TABLE, f"event_type IN ({_PREVIOUS_TYPES})")
