"""Analytics boundaries at committed Plus checkout and billing transitions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.analytics.models import BusinessEvent, BusinessEventOutbox
from app.modules.authorization.models import Entitlement
from app.modules.payments.models import Payment
from app.modules.payments.service import PaymentsService
from app.modules.subscriptions.models import Subscription, SubscriptionEvent, SubscriptionPlan
from app.modules.subscriptions.service import SubscriptionsService
from app.modules.users.models import User

pytestmark = pytest.mark.usefixtures("_setup_database")
_UNUSED_HASH = "not-used-for-authentication"


@pytest.mark.parametrize("case", ["enabled", "disabled", "outbox-rejected"])
async def test_plus_checkout_records_intent_with_payment_before_dispatch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", case != "disabled")
    monkeypatch.setattr(settings, "YOOKASSA_PROVENANCE_ENABLED", False)
    user = User(email="checkout-fact@example.invalid", hashed_password=_UNUSED_HASH)
    db_session.add(user)
    await db_session.flush()
    owner = user.id
    await db_session.commit()
    calls = 0

    async def create(_provider: object, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"id": "synthetic-payment", "status": "pending"}

    monkeypatch.setattr("app.modules.payments.service.YooKassaProvider.create_payment", create)
    service = SubscriptionsService(db_session)
    if case == "outbox-rejected":
        await db_session.execute(text("ALTER TABLE business_event_outbox ADD CHECK (false)"))
        await db_session.commit()
        with pytest.raises(IntegrityError):
            await service.create_checkout(user_id=owner, plan_code="astrotype_plus_monthly", return_url="")
        checkout = None
    else:
        checkout = await service.create_checkout(user_id=owner, plan_code="astrotype_plus_monthly", return_url="")
    await db_session.commit()

    engine = db_session.bind
    assert isinstance(engine, AsyncEngine)
    async with async_sessionmaker(engine)() as fresh:
        facts = (await fresh.scalars(select(BusinessEvent))).all()
        deliveries = (await fresh.scalars(select(BusinessEventOutbox))).all()
        if checkout is None:
            assert calls == 0 and not facts and not deliveries
            assert await fresh.scalar(select(Payment.id)) is None
            assert await fresh.scalar(select(Subscription.id)) is None
        else:
            assert calls == 1
            payment = await fresh.get(Payment, checkout.payment_id)
            assert payment is not None and payment.paid_at is None
            if case == "disabled":
                assert not facts and not deliveries
            else:
                (fact,) = facts
                (delivery,) = deliveries
                assert fact.event_type == "checkout_created" and fact.entity_id == payment.id
                assert fact.subject_id == owner and fact.occurred_at == payment.created_at
                assert (
                    fact.product == "plus" and fact.mode == "unknown" and fact.details == {} and fact.source_id is None
                )
                assert delivery.event_id == fact.id and delivery.destination == "internal_projection"


@pytest.mark.parametrize("case", ["enabled", "disabled", "outbox-rejected"])
async def test_local_cancellation_does_not_claim_confirmed_renewal_stop(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", case != "disabled")
    now = datetime(2026, 1, 15, tzinfo=UTC)
    user = User(email="cancel-fact@example.invalid", hashed_password=_UNUSED_HASH)
    plan = SubscriptionPlan(
        plan_code="astrotype_plus_monthly", display_name="Plus", amount=999, billing_interval="month", interval_count=1
    )
    db_session.add_all([user, plan])
    await db_session.flush()
    owner = user.id
    subscription = Subscription(
        user_id=owner,
        plan_id=plan.id,
        provider="yookassa",
        status="active",
        current_period_start=now - timedelta(days=5),
        current_period_end=now + timedelta(days=20),
        metadata_json={"plan_code": plan.plan_code},
    )
    db_session.add(subscription)
    await db_session.flush()
    sub_id = subscription.id
    await db_session.commit()
    service = SubscriptionsService(db_session)
    engine = db_session.bind
    assert isinstance(engine, AsyncEngine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def cancel(moment: datetime) -> None:
        await service.cancel_at_period_end(subscription_id=sub_id, user_id=owner, reason="private reason", now=moment)

    if case == "outbox-rejected":
        await db_session.execute(text("ALTER TABLE business_event_outbox ADD CHECK (false)"))
        await db_session.commit()
    async with sessions.begin() as stale:
        preloaded = await stale.get(Subscription, sub_id)
        assert preloaded is not None and preloaded.cancel_at_period_end is False
        await cancel(now)
        await db_session.commit()
        await SubscriptionsService(stale).cancel_at_period_end(
            subscription_id=sub_id, user_id=owner, reason="replayed", now=now + timedelta(seconds=1)
        )
    if case == "enabled":
        await service.resume(subscription_id=sub_id, user_id=owner, now=now + timedelta(seconds=2))
        await db_session.commit()
        await cancel(now + timedelta(seconds=3))
    await db_session.commit()

    async with sessions() as fresh:
        saved = await fresh.get(Subscription, sub_id)
        assert saved is not None and saved.current_period_end == now + timedelta(days=20)
        events = (
            await fresh.scalars(
                select(SubscriptionEvent)
                .where(SubscriptionEvent.event_type == "cancel_requested")
                .order_by(SubscriptionEvent.effective_at)
            )
        ).all()
        assert not (await fresh.scalars(select(BusinessEvent))).all()
        assert not (await fresh.scalars(select(BusinessEventOutbox))).all()
        assert saved.status == "cancel_scheduled" and saved.cancel_at_period_end
        expected_times = [now, now + timedelta(seconds=3)] if case == "enabled" else [now]
        assert saved.cancelled_at == expected_times[-1]
        assert [event.effective_at for event in events] == expected_times


async def test_unbound_renewal_extends_access_without_certifying_revenue(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setattr(settings, "YOOKASSA_SECRET_KEY", "synthetic-key")
    old_end = datetime(2026, 1, 15, tzinfo=UTC)
    new_end = datetime(2026, 2, 15, tzinfo=UTC)
    user = User(email="renewal-fact@example.invalid", hashed_password=_UNUSED_HASH)
    plan = SubscriptionPlan(
        plan_code="astrotype_plus_monthly", display_name="Plus", amount=999, billing_interval="month", interval_count=1
    )
    db_session.add_all([user, plan])
    await db_session.flush()
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        provider="yookassa",
        status="active",
        current_period_start=old_end - timedelta(days=31),
        current_period_end=old_end,
        metadata_json={"plan_code": plan.plan_code},
    )
    db_session.add(sub)
    await db_session.flush()
    sub_id = sub.id
    metadata = {
        "product_id": plan.plan_code,
        "plan_code": plan.plan_code,
        "subscription_id": str(sub_id),
        "billing_reason": "renewal",
    }
    payment = Payment(
        user_id=user.id,
        subscription_id=sub_id,
        provider="yookassa",
        provider_payment_id="synthetic-renewal",
        amount=999,
        metadata_json=metadata,
    )
    db_session.add(payment)
    await db_session.flush()
    payment_id = payment.id
    canonical = {
        "id": "synthetic-renewal",
        "status": "succeeded",
        "paid": True,
        "test": False,
        "recipient": {"account_id": "synthetic-shop"},
        "amount": {"value": "999.00", "currency": "RUB"},
        "metadata": {**metadata, "payment_id": str(payment_id), "user_id": str(user.id)},
    }
    await db_session.commit()

    async def get_payment(_provider: object, provider_payment_id: str) -> dict[str, Any]:
        assert provider_payment_id == canonical["id"]
        return canonical

    monkeypatch.setattr("app.modules.payments.service.YooKassaProvider.get_payment", get_payment)
    engine = db_session.bind
    assert isinstance(engine, AsyncEngine)
    sessions = async_sessionmaker(engine)
    for _ in range(2):
        async with sessions.begin() as session:
            result = await PaymentsService(session).handle_webhook(
                "yookassa", {"event": "payment.succeeded", "object": {"id": canonical["id"]}}
            )
            assert result["processed"] is True

    async with sessions() as fresh:
        saved = await fresh.get(Payment, payment_id)
        current = await fresh.get(Subscription, sub_id)
        assert saved is not None and saved.paid_at is not None and saved.merchant_binding_id is None
        assert current is not None and current.latest_payment_id == payment_id and current.current_period_end == new_end
        grants = (await fresh.scalars(select(Entitlement).where(Entitlement.source_payment_id == payment_id))).all()
        assert grants and all((grant.starts_at, grant.expires_at) == (old_end, new_end) for grant in grants)
        (renewal,) = (await fresh.scalars(select(SubscriptionEvent))).all()
        assert renewal.event_type == "renewal_succeeded"
        assert await fresh.scalar(select(BusinessEvent.id)) is None
        assert await fresh.scalar(select(BusinessEventOutbox.id)) is None
