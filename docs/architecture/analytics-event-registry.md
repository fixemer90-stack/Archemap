# E23 Analytics event registry v1

**Цель (SMART):** до подключения producers S03 закрепить конечный whitelist событий, authoritative producer и privacy/dedup границы; каждое новое событие получает executable schema и negative tests.

[Contract](./business-monitoring-contract.md), [Feature](../features/E23-business-monitoring/FEATURE.md).

## Internal registry

| Event                       | Authority                                      | Semantic identity                            |
| --------------------------- | ---------------------------------------------- | -------------------------------------------- |
| registration_completed      | committed auth/OAuth account creation          | user creation UUID                           |
| account_verified            | actual committed verification transition       | user/verification transition UUID            |
| basic_report_ready          | persisted basic Self usable artifact           | artifact/version UUID                        |
| checkout_created            | durable backend billing intent                 | local intent/payment UUID                    |
| payment_confirmed           | canonical confirmed PSP/local transition       | local payment UUID bound to merchant/mode    |
| refund_confirmed            | canonical refund path, not suspend helper      | persisted refund UUID                        |
| subscription_period_started | committed initial paid period                  | source payment/period UUID                   |
| renewal_confirmed           | canonical paid renewal result                  | renewal payment/period UUID                  |
| renewal_canceled            | committed future-renewal cancellation          | persisted cancellation identity              |
| report_requested            | accepted new/reuse/resume generation operation | operation/generation UUID                    |
| report_ready                | durable complete/usable terminal result        | immutable result UUID                        |
| report_partial              | durable partial terminal result                | immutable partial/version UUID               |
| report_failed               | persisted failed operation, not raw exception  | operation/attempt UUID                       |
| report_opened               | ownership-checked first-party observed reader  | view/dedup identity; never inferred from GET |
| report_interaction          | ownership-checked first-party reader gesture   | one `toc_click` per opaque delivery nonce    |
| provider_usage_observed     | actual attempt accounting                      | attempt UUID with provenance/coverage        |

Typed common metadata: schema_version=1; canonical UUID entity identity and optional subject; UTC-aware occurrence and recorded timestamps; mode in unknown/test/live; product in self/career/child/plus or absent; bounded numeric/enum details only. No free-text key/payload or automatic ORM serialization. A random event_id per retry is not semantic dedup. Persist original occurrence time; replays cannot drift the financial/source fact.

Unknown/naive/nonfinite/coerced-bool counts/extra keys are invalid. Details use an explicit closed schema; any newly admitted parameter requires contract/schema/test review. Only `registration_completed` may carry `registration_method` (`email` or `oauth`); absence means unclassified, not `email`. Neither value carries addresses, provider identities or tokens. Full executable field definitions live in `analytics.schemas` and must remain narrower than privacy allowlists.

## Browser/public registry

Only landing_view, signup_cta_click and plus_interest_click are public marketing goals. Only allowlisted public routes/placements/campaign codes after opt-in. Private `report_opened` and `report_interaction` are first-party only and never include prose, birth data, URLs or TOC targets. Browser cannot authorize money, account verification or report readiness.

## Delivery versioning

S02 initially supports internal_projection destination only. Yandex conversion export needs S08 and explicit gates, not reuse of an internal claim retry as external exactly-once proof. New event kinds/fields/destinations require registry + schema + tests updated together. Retention/anonymization must preserve unrelated billing/report history and never use aggregate cleanup as permission to delete business source rows.

### S11 reader engagement

- Browser collection is off unless `NEXT_PUBLIC_REPORT_ENGAGEMENT_ENABLED=true` is set **at frontend build time**. No SDK, new cookie, storage, retry queue, auth refresh call, or third-party request is needed. Leave the build flag off until activation is approved. Rebuild with it off to stop browser observations; this does not change existing collector clients.
- Both events use the same-origin `POST /api/v1/analytics/events`. `report_opened` keeps its existing request and owner/report deduplication. The S11 sender observes only visible ready readers (`complete` for Self, `ready` for Career and non-limited Child). Opening the TOC itself is not a recorded interaction; following an actual link in it is. Glossary and other actions are out of scope.
- `report_interaction` additionally requires backend `REPORT_INTERACTION_ENABLED=true` and the existing `BUSINESS_MONITORING_ENABLED` gate. Disable the former to reject new interactions without affecting `report_opened`. The API authorizes the owner and readiness; the browser supplies the report UUID and a fresh UUID per gesture. Replay under the same owner/product/report is one fact. Only a derived entity UUID, authenticated owner, product, server time and the fixed `toc_click` code enter the existing erasure/retention-scoped business journal. No report ID, nonce or payload is stored raw. Drops count as unobserved, not as evidence that no engagement occurred.
