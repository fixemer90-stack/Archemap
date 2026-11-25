# S04: Production webhook readiness

## Status

🟡 Runbook готов; live YooKassa smoke не выполнен в этой среде

До боевого окна: [S16 — схема чеков](./S16-production-receipts.md), [S17 — выключатель](./S17-checkout-kill-switch.md), [S18 — готовность магазина](./S18-yookassa-merchant-readiness.md) и ручная процедура из [S19](./S19-yookassa-refund-lifecycle.md). Отдельное разрешение на выкладку не является разрешением на реальное списание, возврат или повторный smoke.

## Context

The code path is not production-ready until YooKassa can reach the live webhook URL and operators can verify payment-to-entitlement activation from logs/database state.

## Source architecture

- `../../architecture/current-payment-confirmation-flow.md`
- Parent feature: `./FEATURE.md`
- Production smoke runbook: `../../implementation/payment-confirmation-production-smoke.md`
- Production cutover runbook: `../../deployment/yookassa-production-cutover.md`

## Files affected

- deployment environment configuration
- YooKassa merchant cabinet settings
- backend logs
- database inspection runbook
- `docs/implementation/payment-confirmation-production-smoke.md`
- `docs/architecture/current-payment-confirmation-flow.md`

## Implemented readiness assets

- Backend webhook endpoint exists at `POST /api/v1/payments/webhooks/yookassa`.
- Webhook processing stores raw events before reconciliation.
- Reconciliation fetches YooKassa canonical payment server-to-server.
- Production smoke runbook records exact HTTPS, UI, database and log checks.
- Production cutover runbook records credentials, merchant-cabinet setup,
  fiscalization gate, deployment order, provider probe and rollback.

## Acceptance criteria

- [ ] Production `YOOKASSA_SHOP_ID` and `YOOKASSA_SECRET_KEY` are configured in the deployed runtime.
- [ ] Production credentials pass a server-side YooKassa API probe without being printed.
- [ ] Merchant/accounting owner confirms the receipt/54-FZ scheme used by production.
- [ ] YooKassa webhook URL is registered for the production/staging backend.
- [ ] The current endpoint is subscribed only to supported payment events (`payment.succeeded`, `payment.canceled`).
- [ ] Webhook URL is externally reachable over HTTPS.
- [ ] Согласованы оператор, окно, проверенная резервная копия/откат, отдельный аккаунт и точная серверная цена initial Plus; тестовый магазин проверен до боевого.
- [ ] Разрешённый initial Plus платёж в LIVE создаёт автоматическое уведомление ЮKassa с обработанной строкой webhook; fallback или ручной replay отдельно этот критерий не закрывают.
- [ ] Канонический GET подтверждает `succeeded`, `paid=true`, боевой магазин/режим и точное совпадение суммы, валюты и metadata; локально `payments.status='succeeded'` и `paid_at` заполнен.
- [ ] Тот же пользователь получает оплаченный период Plus и действующий entitlement от того же платежа; проверен billing UI, платный ресурс и фискальный результат по схеме S16.
- [ ] Failure/cancelled payment does not produce active access.
- [x] Operator runbook exists with exact database/log checks for the criteria above.
- [x] Test-to-production cutover runbook exists with explicit go/no-go gates and rollback.

## Verification

Local regression command:

```bash
cd backend
./.venv/bin/python -m pytest tests/unit/test_payments.py -q
```

Production smoke command/checklist:

```text
docs/implementation/payment-confirmation-production-smoke.md
```

Test-to-production cutover:

```text
docs/deployment/yookassa-production-cutover.md
```

Live merchant-cabinet registration and deployed HTTPS webhook delivery require environment access outside this local repo checkout.
