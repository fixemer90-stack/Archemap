# Story E6.S12: Renewal webhook lifecycle

Status: ✅ Готово локально
Feature: [E6 Billing & subscriptions](./FEATURE.md)
Architecture: [Monthly Plus subscription contract](../../architecture/monthly-plus-subscription-contract.md)

## Context

Monthly SaaS is not finished after the first payment. Every renewal must be confirmed server-to-server and must extend the paid period only when the provider confirms successful paid renewal.

## Goal

Define and implement renewal handling for monthly Plus: renewal pending, succeeded, failed/past-due and expired transitions.

## What to do

1. Verify the exact YooKassa recurring/autopayment mechanism available to the merchant account.
2. Store provider recurring identifiers required for renewal reconciliation.
3. Process renewal success events idempotently.
4. Extend `current_period_end` by one month only after successful paid renewal.
5. Record failed renewal without extending access.
6. Expire or past-due subscriptions when renewal failure crosses the policy boundary.

## Acceptance criteria

- [x] Provider renewal event is stored before processing.
- [x] Renewal success is reconciled against canonical YooKassa payment object.
- [x] Renewal success extends current period by exactly one billing interval.
- [x] Duplicate renewal events do not double-extend the period.
- [x] Renewal failure does not extend period.
- [x] Past-due/expired transitions are explicit and visible in billing access state.

The checked criteria above cover local reconciliation of a renewal payment and subscription state transitions, not creation of an automatic charge. `backend/workers/tasks/renewals.py` is still a placeholder: implement bounded due-subscription selection, opt-in and cancellation checks, pinned merchant/payment method, one durable operation per period and reconciliation of ambiguous outcomes before enabling auto-renewal. Merchant capability and a separately authorized real recurring charge remain open. [S04](./S04-production-webhook-readiness.md) accepts only the first paid period.

## Verification target

```bash
cd backend
./.venv/bin/python -m pytest tests/unit/test_subscriptions_renewal.py tests/unit/test_payments.py -q
./.venv/bin/python -m ruff check app/modules/subscriptions app/modules/payments tests/unit/test_subscriptions_renewal.py
./.venv/bin/python -m mypy app/modules/subscriptions app/modules/payments tests/unit/test_subscriptions_renewal.py
```
