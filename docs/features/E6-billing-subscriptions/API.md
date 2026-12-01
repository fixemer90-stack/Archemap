# E6 API contract: billing and payment confirmation

## Status

🟡 Частично реализовано

## Implemented endpoints

### POST /api/v1/payments

Creates a payment attempt for a server-owned product/catalog entry.

Client request must contain only the product identifier and return URL:

```json
{
  "product_id": "self_full",
  "return_url": "https://astrotype.ru/billing?checkout=return"
}
```

The client must not send:

- amount;
- currency;
- description;
- commercial metadata;
- entitlement/account-tier target.

Backend responsibilities:

1. Load product/catalog details server-side.
2. Create local `payments` row with `status='pending'`.
3. Create YooKassa payment with backend-owned amount/currency/metadata.
4. Store provider id and confirmation URL.
5. Return confirmation URL to frontend.

### POST /api/v1/payments/webhooks/yookassa

Receives YooKassa events.

Backend responsibilities:

1. Parse and store raw webhook body.
2. Extract provider payment id.
3. Fetch canonical payment object from YooKassa.
4. Validate provider object against local immutable payment facts.
5. Update local payment status.
6. Grant entitlement only when status is `succeeded` and `paid` is true.

## Reconciliation checks

| Check            | Rule                                                                      |
| ---------------- | ------------------------------------------------------------------------- |
| Provider id      | Provider object id equals local `payments.provider_payment_id`            |
| Amount           | Provider amount equals local amount                                       |
| Currency         | Provider currency equals local currency                                   |
| Local payment id | Provider metadata `payment_id` equals local payment id                    |
| User id          | Provider metadata `user_id` equals local user id                          |
| Product id       | Provider metadata `product_id` equals local payment metadata `product_id` |
| Product          | Provider metadata `product` equals local payment metadata `product`       |
| Paid success     | `status='succeeded'` requires `paid=true`                                 |

## Implemented access-state endpoint

### GET /api/v1/billing/access

Returns the current billing/access state for the authenticated user.

Suggested response:

```json
{
  "account_tier": "free",
  "access_state": "checkout_pending",
  "entitlements": [
    {
      "product": "self",
      "status": "active",
      "starts_at": "2026-08-31T12:00:00Z",
      "expires_at": null
    }
  ],
  "latest_payment": {
    "id": "uuid",
    "product_id": "self_full",
    "status": "pending",
    "created_at": "2026-08-31T12:00:00Z",
    "paid_at": null
  }
}
```

Allowed `access_state` values:

- `free`
- `checkout_pending`
- `plus_active`
- `cancel_scheduled`
- `past_due`
- `payment_failed`
- `plus_inactive`
- `plus_expired`
- `plus_suspended`

### Astrotype v2 report entitlement gates

Paid self-report payloads require active `self` entitlement:

- `GET /api/v1/astrotype-v2/reports/{report_id}` returns safe locked metadata instead of full paid payload when access is missing.
- `GET /api/v1/astrotype-v2/reports/{report_id}/pdf` returns HTTP 402 when access is missing.
- `GET /api/v1/astrotype-v2/reports/{report_id}/progress` returns HTTP 402 when access is missing.
- `GET /api/v1/astrotype-v2/reports/{report_id}/facts` returns HTTP 402 when access is missing.
- `GET /api/v1/astrotype-v2/reports/{report_id}/infographic` returns HTTP 402 when access is missing.
- `GET /api/v1/astrotype-v2/reports/{report_id}/segments` returns HTTP 402 when access is missing.
- `POST /api/v1/astrotype-v2/reports/{report_id}/regenerate` returns HTTP 402 when access is missing.

Locked response shape:

```json
{
  "access_state": "locked",
  "required_product": "self",
  "reason": "missing_entitlement",
  "upgrade": {
    "title": "Нужен Plus",
    "description": "Полный отчёт открывается после подтверждения оплаты.",
    "href": "/billing"
  }
}
```

### GET /api/v1/payments/{payment_id}

Optional helper if the frontend later needs payment-attempt-specific status. It must not expose provider secrets, raw webhook payloads, or internal reconciliation errors beyond safe user-facing categories.

## Frontend integration rules

- `/billing` starts monthly Plus checkout through `POST /api/v1/subscriptions/checkout`; `POST /api/v1/payments` is the legacy product checkout and does not revive retired SKUs.
- After return from YooKassa, `/billing?checkout=return` fetches `GET /api/v1/billing/access`.
- Frontend displays backend status; it does not infer success from URL state.
- If status is pending, frontend can poll for a bounded time.
- If status is failed/cancelled, frontend offers retry.
- If status is active, frontend shows Plus/account access as active.

## Error and safety rules

- With `CHECKOUT_ENABLED=false` (the server default), authenticated, schema-valid requests to both checkout POSTs receive HTTP 503 with `{"detail":"New checkout is temporarily unavailable","code":"checkout_disabled"}` before any checkout write or provider call. The optional Caddy emergency block returns the same JSON on these POSTs before proxying.
- This response is an admission refusal, not a payment status. `/billing` uses local copy keyed by `checkout_disabled`; it does not redirect, mark a payment failed, or submit again automatically. Webhook processing, reconciliation of existing payments, billing reads and entitlement checks continue.
- Invalid webhook JSON returns HTTP 400.
- Provider reconciliation failure must not activate access.
- Metadata mismatch must not activate access.
- `succeeded` without `paid=true` must not activate access.
- Duplicate webhook delivery must be idempotent.
- Secrets and full payment-card data must never be returned to frontend or committed to docs.

---

## Monthly SaaS subscription API

Status: implemented locally; live recurring YooKassa capability and delivery
remain external gates.

Monthly Plus uses subscription-owned checkout and lifecycle endpoints instead of the legacy product-only UI checkout.

### POST /api/v1/subscriptions/checkout

Creates a checkout attempt for the server-owned monthly Plus plan.

Request:

```json
{
  "plan_code": "astrotype_plus_monthly",
  "return_url": "https://astrotype.ru/billing?checkout=return"
}
```

Response:

```json
{
  "subscription_id": "uuid",
  "payment_id": "uuid",
  "status": "checkout_pending",
  "confirmation_url": "https://yookassa.ru/checkout/...",
  "current_period_start": null,
  "current_period_end": null
}
```

### GET /api/v1/billing/access monthly shape

For monthly Plus, billing access must expose subscription period and renewal state:

```json
{
  "account_tier": "plus",
  "access_state": "plus_active",
  "subscription": {
    "id": "uuid",
    "plan_code": "astrotype_plus_monthly",
    "status": "active",
    "current_period_start": "2026-09-04T10:34:18Z",
    "current_period_end": "2026-10-04T10:34:18Z",
    "cancel_at_period_end": false,
    "next_billing_at": "2026-10-04T10:34:18Z",
    "grace_until": null
  },
  "entitlements": [
    {
      "product": "self",
      "status": "active",
      "starts_at": "2026-09-04T10:34:18Z",
      "expires_at": "2026-10-04T10:34:18Z"
    }
  ],
  "latest_payment": {
    "id": "uuid",
    "product_id": "astrotype_plus_monthly",
    "status": "succeeded",
    "created_at": "2026-09-04T10:33:00Z",
    "paid_at": "2026-09-04T10:34:18Z"
  }
}
```

### Monthly subscription states

Monthly `access_state` values extend the one-time payment baseline:

- `free`
- `checkout_pending`
- `plus_active`
- `cancel_scheduled`
- `past_due`
- `payment_failed`
- `plus_expired`
- `plus_suspended`

### POST /api/v1/subscriptions/{subscription_id}/cancel

Cancels future renewal after provider-side cancellation/reconciliation succeeds. Access remains active until `current_period_end` unless provider/legal state requires immediate suspension.

### POST /api/v1/subscriptions/{subscription_id}/resume

Resumes renewal before `current_period_end` when provider capability allows it.

### Monthly Plus API invariants

- Monthly Plus cannot be active without `current_period_end`.
- Monthly Plus entitlements must have `expires_at = current_period_end`.
- Renewals extend `current_period_end` only after backend-confirmed successful provider payment.
- Failed renewal does not extend access.
- Cancellation does not revoke already-paid access before period end.
- Frontend renders dates from backend only; it must not synthesize expiry or renewal dates.

## Admin/support subscription API

Status: implemented locally. Both endpoints require an active verified
superuser.

### GET /api/v1/admin/subscriptions/support

Query parameter: `email`.

Returns support-safe subscription state:

- user and subscription identifiers;
- plan code/display name;
- lifecycle status;
- current paid period and next billing date;
- latest payment id/status;
- up to 100 append-only subscription events.

It does not return provider credentials, card data, raw webhook payloads or
payment secrets.

### POST /api/v1/admin/subscriptions/reconcile

```json
{
  "email": "user@example.com",
  "reason": "support ticket BILL-42"
}
```

The reason is mandatory. Before provider reconciliation, the backend appends a
`manual_reconciliation_requested` event containing the reason and operator user
id. The operation reconciles the latest pending provider payment; it does not
directly edit subscription dates or grant access.

## Subscription observability contract

- structured log event: `subscription_transition`;
- OTEL counter: `subscription_state_transitions`;
- OTEL counter: `subscription_operation_failures`;
- bounded attributes only; email, raw provider payloads and exception text are
  not metric labels;
- staging Prometheus rules are defined in
  `deploy/prometheus-subscriptions.rules.yaml`.
