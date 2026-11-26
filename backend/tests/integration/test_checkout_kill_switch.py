"""Checkout admission must not interrupt settlement of an accepted payment."""

from dataclasses import replace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import settings
from app.core.exceptions import ArchemapError
from app.dependencies import get_current_user
from app.main import app
from app.modules.analytics.models import BusinessEvent, BusinessEventOutbox
from app.modules.authorization.models import Entitlement
from app.modules.authorization.service import EntitlementsService
from app.modules.catalog.service import PRODUCT_CATALOG
from app.modules.payments.models import Payment, PaymentWebhook
from app.modules.payments.service import PaymentsService
from app.modules.subscriptions.models import Subscription, SubscriptionEvent, SubscriptionPlan
from app.modules.subscriptions.service import SubscriptionsService
from app.modules.users.models import User

_SWITCH_ERROR = {"detail": "New checkout is temporarily unavailable", "code": "checkout_disabled"}
_NEW_CHECKOUT_ROWS = (SubscriptionPlan, Subscription, Payment, BusinessEvent, BusinessEventOutbox)
_RETURN = "https://example.invalid/billing?checkout=return"
_CHECKOUT = {"plan_code": "astrotype_plus_monthly", "return_url": _RETURN}
_LEGACY = {"product_id": "self_full", "return_url": _RETURN}
_UNUSED_HASH = "not-used-for-authentication"


@pytest.mark.usefixtures("_setup_database")
@pytest.mark.parametrize("settlement", ["webhook", "reconciliation"])
async def test_checkout_pause_preserves_settlement_and_access(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, settlement: str
) -> None:
    monkeypatch.setattr(settings, "CHECKOUT_ENABLED", False)
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "YOOKASSA_PROVENANCE_ENABLED", False)
    monkeypatch.setattr(settings, "YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setattr(settings, "YOOKASSA_SECRET_KEY", "synthetic-key")
    # Retired SKUs remain retired in production; this tests the legacy writer if a SKU is offered.
    monkeypatch.setitem(PRODUCT_CATALOG, "self_full", replace(PRODUCT_CATALOG["self_full"], purchasable=True))
    user = User(email="checkout-switch@example.invalid", hashed_password=_UNUSED_HASH)
    db_session.add(user)
    await db_session.commit()
    app.dependency_overrides[get_current_user] = lambda: user.id
    engine = db_session.bind
    assert isinstance(engine, AsyncEngine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    creates: list[str] = []
    canonical: dict[str, dict[str, Any]] = {}

    async def create(
        _provider: object, *, amount: float, currency: str, metadata: dict[str, Any], **_: Any
    ) -> dict[str, Any]:
        provider_id = f"synthetic-{len(creates)}"
        creates.append(provider_id)
        canonical[provider_id] = {
            "id": provider_id,
            "status": "succeeded",
            "paid": True,
            "amount": {"value": f"{amount:.2f}", "currency": currency},
            "metadata": metadata,
        }
        return {
            "id": provider_id,
            "status": "pending",
            "confirmation": {"type": "redirect", "confirmation_url": "https://example.invalid/pay"},
        }

    async def get(_provider: object, provider_payment_id: str) -> dict[str, Any]:
        return canonical[provider_payment_id]

    monkeypatch.setattr("app.modules.payments.service.YooKassaProvider.create_payment", create)
    monkeypatch.setattr("app.modules.payments.service.YooKassaProvider.get_payment", get)

    for path, body in (("subscriptions/checkout", _CHECKOUT), ("payments", _LEGACY)):
        response = await client.post(f"/api/v1/{path}", json=body)
        assert response.status_code == 503, response.text
        assert response.json() == _SWITCH_ERROR
    # An internal caller may catch the error and commit; it must still leave no new rows.
    with pytest.raises(ArchemapError, match=_SWITCH_ERROR["detail"]):
        await SubscriptionsService(db_session).create_checkout(user_id=user.id, **_CHECKOUT)
    with pytest.raises(ArchemapError, match=_SWITCH_ERROR["detail"]):
        await PaymentsService(db_session).create_payment(user.id, 1, provider_payment_method_id="saved")
    await db_session.commit()
    async with sessions() as readback:
        for model in _NEW_CHECKOUT_ROWS:
            assert await readback.scalar(select(func.count()).select_from(model)) == 0
    assert creates == []

    monkeypatch.setattr(settings, "CHECKOUT_ENABLED", True)
    # The shared ASGI client overrides get_db; commit explicitly to simulate request completion.
    legacy = await client.post("/api/v1/payments", json=_LEGACY)
    assert legacy.status_code == 200, legacy.text
    await db_session.commit()
    checkout = await client.post("/api/v1/subscriptions/checkout", json=_CHECKOUT)
    assert checkout.status_code == 200, checkout.text
    assert checkout.json()["status"] == "checkout_pending"
    await db_session.commit()
    assert creates == ["synthetic-0", "synthetic-1"]

    monkeypatch.setattr(settings, "CHECKOUT_ENABLED", False)
    webhook = {"event": "payment.succeeded", "object": {"id": "synthetic-1"}}
    if settlement == "reconciliation":
        async with sessions.begin() as session:
            await PaymentsService(session).reconcile_latest_pending_provider_payment(user.id)
        async with sessions() as readback:
            reconciled = await readback.scalar(select(Payment).where(Payment.provider_payment_id == "synthetic-1"))
            assert reconciled is not None and reconciled.status == "succeeded"
    # Duplicate webhook delivery, including after reconciliation, must not regrant access.
    for _ in range(2):
        delivered = await client.post("/api/v1/payments/webhooks/yookassa", json=webhook)
        assert delivered.status_code == 200, delivered.text
        assert delivered.json()["processed"] is True
        await db_session.commit()

    access = await client.get("/api/v1/billing/access")
    assert access.status_code == 200, access.text
    assert access.json()["account_tier"] == "plus"
    assert access.json()["access_state"] == "plus_active"
    assert set(access.json()["accessible_products"]) == {"self", "career", "love", "child"}
    assert access.json()["subscription"]["status"] == "active"
    listing = await client.get("/api/v1/payments")
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 2
    async with sessions() as readback:
        payment = await readback.scalar(select(Payment).where(Payment.provider_payment_id == "synthetic-1"))
        assert payment is not None and payment.status == "succeeded" and payment.paid_at is not None
        assert await EntitlementsService(readback).has_active_plus_access(user.id)
        grants = (await readback.scalars(select(Entitlement).where(Entitlement.source_payment_id == payment.id))).all()
        assert {grant.product for grant in grants} == {"self", "career", "love", "child"}
        assert len(grants) == 4
        assert all(grant.status == "active" for grant in grants)
        assert (
            await readback.scalar(select(func.count()).select_from(PaymentWebhook).where(PaymentWebhook.processed)) == 2
        )
        assert (
            await readback.scalar(
                select(func.count())
                .select_from(SubscriptionEvent)
                .where(SubscriptionEvent.event_type == "initial_payment_succeeded")
            )
            == 1
        )
    assert creates == ["synthetic-0", "synthetic-1"]
