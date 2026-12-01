# SRS: E6 — Billing & Subscriptions

Версия: 1.1
Дата: 2026-10-09
Статус: Locally implemented; live YooKassa, alert delivery and E8 matrix gates remain open
Источник: `docs/features/E6-billing-subscriptions/`

---

## 1. Введение

### 1.1 Назначение

Документ описывает программные требования к модулю Billing & Subscriptions для Astrotype как к системе управления коммерческим доступом Free vs Plus.

### 1.2 Область применения

E6 покрывает не только payment processing, но и весь access contract:

- pricing/catalog;
- checkout creation;
- payment confirmation;
- entitlement activation;
- preview/full gating в reports и products;
- billing/account state для frontend.

### 1.3 Определения

| Термин       | Определение                                                                                    |
| ------------ | ---------------------------------------------------------------------------------------------- |
| Free         | Базовый бесплатный режим: доступен базовый натальный отчёт                                     |
| Plus         | Платный режим: базовый и все остальные отчёты при активном доступе                             |
| Access state | Текущее коммерческое состояние пользователя (`free`, `checkout_pending`, `plus_active` и т.д.) |
| Entitlement  | Backend-запись, подтверждающая доступ пользователя к продукту/плану                            |
| Preview      | Ограниченная бесплатная версия контента                                                        |
| Full         | Полная платная версия контента                                                                 |
| PSP          | Payment service provider, в MVP — YooKassa                                                     |

### 1.4 Ссылки

| Документ                     | Путь                                                                                                          |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Feature docs                 | `docs/features/E6-billing-subscriptions/`                                                                     |
| Workflow explainer           | `docs/features/E6-billing-subscriptions/WORKFLOW.md`                                                          |
| API explainer                | `docs/features/E6-billing-subscriptions/API.md`                                                               |
| Current implementation audit | `docs/architecture/current-payment-confirmation-flow.md`                                                      |
| Account tier architecture    | `docs/architecture/account-tier-role-foundation.md`                                                           |
| Account tier feature/SRS     | `docs/features/E7-account-tier-role-foundation/FEATURE.md`, `docs/SRS/SRS-E7-account-tier-role-foundation.md` |
| Reports feature              | `docs/features/E5-products-reports/`                                                                          |
| Report UX                    | `docs/features/E10-report-ux-redesign/`                                                                       |
| LLM narrative                | `docs/features/E11-llm-report-narrative/`                                                                     |
| Target monthly SaaS contract | `docs/architecture/monthly-plus-subscription-contract.md`                                                     |
| YooKassa production cutover  | `docs/deployment/yookassa-production-cutover.md`                                                              |

---

## 2. Общее описание

### 2.1 Product perspective

E6 — слой коммерческого доступа между auth/profile/report flows и frontend UX:

```mermaid
flowchart TD
    U[User] --> FE[Frontend]
    FE --> BILL[Billing access state]
    FE --> PAY[Create payment]
    PAY --> PSP[YooKassa]
    PSP --> WH[Webhook reconciliation]
    WH --> ENT[Entitlement activation]
    ENT --> API[Reports/Products access policy]
    API --> FE
```

### 2.2 Функции

| Функция | Описание                           | Story   |
| ------- | ---------------------------------- | ------- |
| F6.1    | Плановый каталог и access matrix   | S01     |
| F6.2    | Lifecycle access state             | S02     |
| F6.3    | YooKassa checkout baseline         | S03     |
| F6.4    | Billing/account summary API        | S04     |
| F6.5    | Payment-to-access orchestration    | S05     |
| F6.6    | Report/product preview/full gating | S06     |
| F6.7    | Entitlement policy engine          | S07     |
| F6.8    | Frontend billing/upsell flow       | S08     |
| F6.9    | Monthly subscription and expiry    | S10-S11 |
| F6.10   | Renewal/cancellation lifecycle     | S12-S13 |
| F6.11   | Billing period management UI       | S14     |
| F6.12   | Support audit and observability    | S15     |

### 2.3 Ограничения

| ID   | Ограничение                                                                                |
| ---- | ------------------------------------------------------------------------------------------ |
| C6.1 | Коммерческие параметры принадлежат backend catalog, а не frontend                          |
| C6.2 | MVP использует единый план Plus и YooKassa как primary PSP                                 |
| C6.3 | Free доступ не должен раскрывать full paid content через API                               |
| C6.4 | Direct route access не должен обходить entitlement checks                                  |
| C6.5 | Возврат с PSP не считается активацией доступа без backend-confirmed webhook/reconciliation |

---

## 3. Функциональные требования

### 3.1 Catalog and access matrix (FR-6.1)

FR-6.1.1 Система ДОЛЖНА иметь server-owned коммерческий каталог планов.

FR-6.1.2 MVP каталог ДОЛЖЕН содержать единый основной план Plus.

FR-6.1.3 Для каждого плана система ДОЛЖНА хранить цену, валюту, интервал и grants/access matrix.

FR-6.1.4 Billing UI и checkout API ДОЛЖНЫ ссылаться на один и тот же catalog contract.

### 3.2 Access lifecycle (FR-6.2)

FR-6.2.1 Система ДОЛЖНА различать состояния `free`,
`checkout_pending`, `plus_active`, `cancel_scheduled`, `past_due`,
`payment_failed`, `plus_inactive`, `plus_expired` и `plus_suspended`.

FR-6.2.2 Переходы между состояниями ДОЛЖНЫ управляться backend-событиями, а не только frontend state.

FR-6.2.3 При неуспешной оплате пользователь ДОЛЖЕН оставаться в Free-compatible режиме.

FR-6.2.4 Система ДОЛЖНА иметь account-level tier/status `free`/`plus` на уровне пользователя.

FR-6.2.5 In the current implementation baseline, `free` and `plus` differ first by displayed/returned account status; monthly subscription expiry and renewal control are target SaaS requirements below.

FR-6.2.6 Target SaaS Plus MUST be a monthly account subscription with explicit `current_period_start` and `current_period_end`.

FR-6.2.7 Plus access MUST be active only while the current paid period is active and unexpired.

FR-6.2.8 Cancellation MUST stop future renewal but preserve access until the paid period end unless refund/chargeback/provider suspension requires immediate deactivation.

### 3.3 Checkout (FR-6.3)

FR-6.3.1 `POST /api/v1/payments` ДОЛЖЕН принимать только server-owned identifier плана/продукта и `return_url`.

FR-6.3.2 Клиент НЕ ДОЛЖЕН задавать amount, currency, description и коммерческое metadata.

FR-6.3.3 Backend ДОЛЖЕН создавать локальный payment record до вызова PSP.

### 3.4 Billing/account state (FR-6.4)

FR-6.4.1 Система ДОЛЖНА иметь endpoint для чтения текущего access state пользователя.

FR-6.4.2 Этот endpoint ДОЛЖЕН возвращать текущий plan/access status, grants и summary последней активной попытки оплаты при необходимости.

Текущее состояние реализации: `GET /api/v1/billing/access` реализован и
возвращает backend-owned `account_tier`, `access_state`, subscription period,
renewal/cancellation state, entitlements и безопасный summary последней оплаты.
`/billing?checkout=return`, billing page, dashboard и sidebar читают backend
значения и не синтезируют даты периода.

### 3.5 Payment confirmation and access activation (FR-6.5)

FR-6.5.1 Webhook handler ДОЛЖЕН сохранять raw webhook payload.

FR-6.5.2 Backend ДОЛЖЕН сверять canonical provider object перед активацией доступа.

FR-6.5.3 Успешная оплата ДОЛЖНА приводить к созданию или обновлению entitlement.

FR-6.5.4 Повторная доставка одного webhook не ДОЛЖНА дублировать entitlement.

FR-6.5.5 Успешная backend-confirmed оплата ДОЛЖНА переводить account tier пользователя в `plus`; наличие display-tier само по себе не заменяет active-access proof.

Текущее состояние реализации: YooKassa checkout, webhook storage, server-side reconciliation, `succeeded + paid=true` success rule, entitlement grant, and status-only account-tier upgrade to `plus` are implemented and covered by `backend/tests/unit/test_payments.py`. See `docs/architecture/current-payment-confirmation-flow.md` for the current audited flow.

### 3.6 Report/product gating (FR-6.6)

FR-6.6.1 Report endpoints ДОЛЖНЫ поддерживать locked/full access modes.

FR-6.6.2 Платные report/product payloads НЕ ДОЛЖНЫ быть доступны бесплатно через прямой вызов route/API.

FR-6.6.3 Free-ответ НЕ ДОЛЖЕН содержать полный закрытый payload с расчётом на визуальное скрытие на frontend.

FR-6.6.4 API ДОЛЖЕН возвращать locked access state и CTA metadata там, где это нужно UX.

FR-6.6.5 Базовый натальный отчёт ДОЛЖЕН быть доступен каждому аутентифицированному аккаунту независимо от уровня Free/Plus.

FR-6.6.6 Каждый другой тип отчёта ДОЛЖЕН требовать активный Plus. Полная матрица и требования к операциям определены в `docs/architecture/account-levels-report-access-policy.md` и `docs/SRS/SRS-E8-account-level-report-access.md`.

### 3.7 Entitlement policy (FR-6.7)

FR-6.7.1 Система ДОЛЖНА иметь backend policy-check, отвечающий, есть ли у пользователя доступ к конкретному продукту/режиму.

FR-6.7.2 Policy-check ДОЛЖЕН учитывать user, product, статус entitlement и срок действия. Access mode is represented by route-level policy for the first self-report gate.

FR-6.7.3 Policy-check ДОЛЖЕН использоваться в report/product endpoints; billing/account flow reads aggregate payment/access state from the payments service.

### 3.8 Frontend flow (FR-6.8)

FR-6.8.1 `/billing?checkout=return` ДОЛЖЕН показывать реальный access state пользователя, а не только маркетинговую заглушку.

FR-6.8.2 После возврата с PSP frontend ДОЛЖЕН перечитывать backend access state.

FR-6.8.3 Locked report sections ДОЛЖНЫ иметь понятный upgrade CTA.

FR-6.8.4 Frontend ДОЛЖЕН различать состояния ожидания подтверждения, активного доступа и неуспешной оплаты.

---

## 4. Нефункциональные требования

| ID      | Требование   | Значение                                                                |
| ------- | ------------ | ----------------------------------------------------------------------- |
| NFR-6.1 | Security     | Коммерческие параметры не доверяются frontend                           |
| NFR-6.2 | Reliability  | Повторный webhook не создаёт дубли доступа                              |
| NFR-6.3 | UX clarity   | Пользователь всегда понимает, есть ли у него доступ или только preview  |
| NFR-6.4 | Auditability | Payment и entitlement события имеют проверяемый trail                   |
| NFR-6.5 | Consistency  | Billing page, checkout и grants используют один catalog source of truth |

---

## 5. Модель данных

### 5.1 Payment

Существующая сущность платежа хранит:

- provider
- provider_payment_id
- amount/currency
- status
- metadata_json
- timestamps (`paid_at`, `failed_at`, `cancelled_at`)

### 5.2 PaymentWebhook

Хранит raw provider event, processing status, idempotency marker и error trail.

### 5.3 Entitlement

Сущность entitlement хранит:

- user_id
- product
- status
- source_payment_id
- starts_at
- expires_at
- metadata_json

### 5.4 Implemented logical access model

Локально реализована следующая логика:

- `free` — entitlement отсутствует
- `plus_active` — account tier равен `plus` и/или active entitlement существует, в зависимости от endpoint contract
- `plus_inactive` — entitlement истёк или отключён
- `checkout_pending` — payment создан/обновляется, но доступ ещё не активирован
- `cancel_scheduled` — автопродление отключено, но оплаченный период активен
- `past_due` — renewal failed; доступ возможен только в явном grace period
- `plus_expired` — оплаченный период завершён
- `plus_suspended` — доступ остановлен provider/legal событием

### 5.5 Monthly subscription audit

`subscription_events` хранит append-only lifecycle events с уникальным
`event_key`, provider event id, effective timestamp и audit metadata. Ручная
reconciliation всегда требует reason и записывает operator user id до
server-to-server проверки PSP.

Account-tier foundation documented separately in `docs/architecture/account-tier-role-foundation.md`, `docs/features/E7-account-tier-role-foundation/FEATURE.md`, and `docs/SRS/SRS-E7-account-tier-role-foundation.md`: first implementation stores and exposes `free`/`plus` status only; product access must remain entitlement-based.

---

## 6. Архитектура и backend responsibilities

### 6.1 Слои

| Слой                          | Ответственность                                 |
| ----------------------------- | ----------------------------------------------- |
| Catalog                       | Коммерческая truth-модель планов и grants       |
| Payments                      | Create/list/get payment, webhook reconciliation |
| Authorization/Entitlements    | Активация и проверка доступа                    |
| Subscriptions                 | Paid periods, renewals, cancellation and events |
| Admin/support                 | Read-only support summary and audited reconcile |
| Reports/Products              | Применение access policy к данным и ответам     |
| Frontend billing/report pages | Рендер access state, preview/full и CTA         |

### 6.2 Backend decision rule

Будущая backend-формула full-доступа:

`confirmed payment + active entitlement + allowed grant for product`

До реализации отдельных gating stories `account_tier` используется только как статус аккаунта. Наличие `account_tier='free'` не должно само по себе блокировать существующие endpoints.

---

## 7. API

### 7.1 Required endpoints

| Endpoint                                     | Назначение                            |
| -------------------------------------------- | ------------------------------------- |
| `GET /api/v1/catalog/plans`                  | Читать server-owned plan catalog      |
| `POST /api/v1/payments`                      | Создать checkout по plan/product id   |
| `GET /api/v1/payments/{id}`                  | Получить статус попытки оплаты        |
| `POST /api/v1/payments/webhooks/yookassa`    | Подтвердить оплату через webhook      |
| `GET /api/v1/billing/access`                 | Получить current access state         |
| `POST /api/v1/subscriptions/checkout`        | Создать monthly Plus checkout         |
| `POST /api/v1/subscriptions/{id}/cancel`     | Отключить renewal в конце периода     |
| `POST /api/v1/subscriptions/{id}/resume`     | Возобновить renewal до expiry         |
| `GET /api/v1/admin/subscriptions/support`    | Support-safe subscription audit       |
| `POST /api/v1/admin/subscriptions/reconcile` | Audited provider reconciliation       |
| `GET /api/v1/reports/...`                    | Получить preview/full report contract |

### 7.2 Response principles

API ДОЛЖЕН возвращать:

- access status отдельно от UI copy;
- grants/access mode явно;
- locked sections явно;
- upgrade CTA metadata там, где это нужно frontend.

---

## 8. Frontend integration

Frontend должен строиться вокруг трёх проверок:

1. какой access state у пользователя;
2. какой access mode разрешён для этого продукта;
3. нужно ли перезагрузить данные после оплаты.

Особенно важно:

- `/billing?checkout=return` читает user access state;
- v2 report page не предполагает full access заранее и умеет показать locked CTA;
- direct route не раскрывает paid report content без backend-grant.
- active monthly Plus всегда показывает backend-provided period end;
- cancel/resume controls refresh backend state after mutation;
- past-due/expired states предлагают retry/reactivation, а
  `cancel_scheduled` не показывается как ошибка.

---

## 9. Критерии верификации

Минимальный набор проверок перед закрытием MVP:

- unit/integration tests на catalog lookup и запрет client-owned pricing;
- webhook reconciliation tests;
- entitlement idempotency tests;
- backend tests на locked/full gating;
- frontend regression checks на free/plus billing states и locked report sections;
- ручной smoke flow: free user → upgrade → webhook → plus active → full report. Live execution tracked by `docs/implementation/payment-confirmation-production-smoke.md`.

---

## 10. Зависимости

- `modules/payments/`
- `modules/catalog/`
- `modules/authorization/`
- `modules/reports/`
- `frontend/src/app/(dashboard)/billing/page.tsx`
- `frontend/src/app/(dashboard)/report/[profileId]/page.tsx`
- `frontend/src/app/(dashboard)/products/*.tsx`

---

## 11. SaaS monthly Plus requirements

Status: S10-S15 implemented and verified locally. Live YooKassa recurring,
webhook, payment and alert-delivery evidence remains open.

### 11.1 Functional requirements

| ID        | Requirement                                                                                                                        |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| FR-6.9.1  | System MUST define a monthly plan `astrotype_plus_monthly` in the backend-owned catalog.                                           |
| FR-6.9.2  | System MUST create a subscription shell before initial checkout and must not activate Plus before provider confirmation.           |
| FR-6.9.3  | Initial successful paid payment MUST set `current_period_start` and `current_period_end = current_period_start + 1 month`.         |
| FR-6.9.4  | Renewal success MUST extend `current_period_end` by exactly one billing interval after server-to-server reconciliation.            |
| FR-6.9.5  | Renewal failure MUST NOT extend access.                                                                                            |
| FR-6.9.6  | `GET /api/v1/billing/access` MUST return subscription status, period end, next billing date and cancellation state.                |
| FR-6.9.7  | Paid APIs MUST deny Plus-only access after `current_period_end`.                                                                   |
| FR-6.9.8  | Monthly Plus entitlements MUST have `expires_at=current_period_end`; `expires_at=NULL` is invalid for subscription-derived access. |
| FR-6.9.9  | User cancellation MUST set cancel-at-period-end semantics, not immediate loss of already-paid access.                              |
| FR-6.9.10 | Subscription state changes MUST be auditable through append-only events.                                                           |

### 11.2 Implemented data model additions

| Table                 | Purpose                                                                                             |
| --------------------- | --------------------------------------------------------------------------------------------------- |
| `subscription_plans`  | Server-owned monthly Plus plan, price, currency, interval and grants.                               |
| `subscriptions`       | User subscription lifecycle, provider identity, status, current paid period and cancellation flags. |
| `subscription_events` | Append-only lifecycle audit trail for provider/local subscription events.                           |

### 11.3 Implemented API additions

| Endpoint                                 | Purpose                                                                    |
| ---------------------------------------- | -------------------------------------------------------------------------- |
| `POST /api/v1/subscriptions/checkout`    | Create monthly Plus checkout attempt.                                      |
| `POST /api/v1/subscriptions/{id}/cancel` | Stop future renewal while keeping current paid-period access.              |
| `POST /api/v1/subscriptions/{id}/resume` | Resume renewal before current period ends.                                 |
| `GET /api/v1/billing/access`             | Extended response with subscription period and renewal/cancellation state. |

### 11.4 Implemented UI requirements

Billing and account surfaces MUST show:

- monthly Plus plan and price;
- active-until date;
- next billing date when renewal is active;
- cancellation scheduled state;
- expired/past-due retry CTA;
- no active Plus state without an explicit period end.

### 11.5 Verification boundary

Local tests prove:

- active access inside paid period;
- inactive access after exact expiry boundary;
- renewal success extends period;
- renewal failure does not extend period;
- cancellation preserves current-period access;
- billing UI renders period and next billing date;
- no subscription-derived entitlement has `expires_at=NULL`.

Live gates remain open for YooKassa merchant configuration, HTTPS webhook
delivery, a real payment-to-period smoke, OTEL/Prometheus readback and alert
notification delivery.

---

## 12. Риски и открытые вопросы

1. Legacy one-time products `self_full` and `career_full` remain available in
   the backend catalog, while the billing UI now uses the monthly
   `astrotype_plus_monthly` checkout. Their retirement/migration policy remains
   a separate compatibility decision.
2. Target decision: Plus is a monthly SaaS subscription. Existing non-expiring access must be handled by an explicit migration/legal/product policy, not silently converted.
3. Решение по уровням принято: базовый Self/natal report доступен Free и Plus; Career, Love, Child и любой другой не-базовый отчёт требуют активный Plus. Детали payload/locked-mode реализуются по E8.
4. `astrotype_plus_monthly` is the source of truth for monthly UI checkout;
   legacy product ids remain compatibility-only until an explicit retirement
   decision.
5. Нужно проверить точную recurring/autopayment capability YooKassa для текущего merchant account before live enablement; local renewal code is not provider evidence.

### Условия боевого запуска initial Plus

E6.S17: `CHECKOUT_ENABLED` по умолчанию выключен. В OFF оба POST создания checkout возвращают `503 checkout_disabled` до записи или обращения к PSP. Приём webhook, сверка начатых платежей, чтение billing и действующие права продолжают работать. Резервная блокировка Caddy не заменяет серверную. Локальная проверка не означает боевую приёмку.

См. [задачи E6.S16–S19](../features/E6-billing-subscriptions/FEATURE.md#stories) и [приёмку E6.S04](../features/E6-billing-subscriptions/S04-production-webhook-readiness.md). До первого реального платежа требуется утверждённая схема чеков, проверенная конфигурация боевого магазина, серверная остановка новых checkout без отключения сверки ранее начатых платежей и принятая ручная процедура возврата. Боевой smoke проверяет автоматическую доставку webhook и каноническое подтверждение одного оплаченного периода и доступа тому же пользователю. Тестовый магазин, возврат браузера и локальное подтверждение через fallback не доказывают автоматическую доставку webhook. Автопродления и автоматизация возвратов принимаются отдельно.
