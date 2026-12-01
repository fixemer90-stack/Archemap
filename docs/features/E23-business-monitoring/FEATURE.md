# E23: Business monitoring and privacy-safe acquisition analytics

**Цель (SMART):** завершить S01–S10 проверяемыми срезами: owner-only business dashboard, typed atomic events, quality/cost visibility и default-off external analytics с отдельной live приёмкой.

Статус: 🟡 E23 не закрыта. В production принят собственный счётчик главной S05 (`e7811dd`, отдельная выкладка поверх `a70372a`) и подтверждён доступ к защищённому обзору. Схема — `e23d7b001`; внутренний сбор доменных событий, алерты, внешняя атрибуция и экспорт в Яндекс выключены. [Удержание и восстановление данных](./retention-restore-runbook.md) и [доставка через существующего бота Hermes](./S07-aggregation-alerts.md) проверены локально и на продакшен не выложены. См. [проверку продакшена и оставшиеся разрывы](./acceptance-gaps.md).

[Пошаговое включение мониторинга на проде](production-activation.md): что уже проверено, что осталось, критерии каждого шага и откат.

## Canonical contracts

- [Business monitoring](../../architecture/business-monitoring-contract.md)
- [Event registry](../../architecture/analytics-event-registry.md)
- [Payment confirmation baseline](../../architecture/current-payment-confirmation-flow.md)

## Stories

| Story                                       | Scope                                                    | Status                                                                                                                |
| ------------------------------------------- | -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| [S01](./S01-kpi-privacy-contract.md)        | KPI, privacy и эксплуатационные gates (T01)              | ✅ Local complete                                                                                                     |
| [S02](./S02-event-outbox.md)                | Typed business events и transactional outbox (T02)       | ✅ Local complete                                                                                                     |
| [S03](./S03-authoritative-producers.md)     | Authoritative domain producers (T03)                     | 🟡 Основные источники реализованы; нет подтверждённых продлений, отмен автопродления и возвратов от PSP               |
| [S04](./S04-business-overview-api.md)       | Read-only business overview API (T04)                    | 🟡 Live RBAC и `no-store` подтверждены; открыты сверка доменных KPI/D7 и репрезентативная нагрузка                    |
| [S05](./S05-consent-attribution-metrica.md) | Consent, attribution и собственный счётчик главной (T05) | ✅ Собственный счётчик принят в production; SDK и внешняя атрибуция отложены                                          |
| [S06](./S06-business-dashboard.md)          | Защищённый business dashboard (T06)                      | 🟡 Live `403`/`200 no-store` и карточка S05 приняты; состояния доменных KPI не приняты                                |
| [S07](./S07-aggregation-alerts.md)          | Aggregation, digest и alerts (T07)                       | 🟡 Hermes-цепочка и откат проверены в изоляции; приватный маршрут, развёртывание и получение в чате открыты           |
| [S08](./S08-yandex-conversion-export.md)    | Gated initial LIVE conversion export (T08)               | 🟡 Проверено с mock HTTP; реальная обработка конверсии Яндексом и review открыты                                      |
| [S09](./S09-cost-coverage-backfill.md)      | Cost coverage и controlled projection backfill (T09)     | 🟡 Локальные проверки стоимости и backfill прошли; актуальная production-сверка и review открыты                      |
| [S10](./S10-verification-rollout.md)        | Integrated verification и rollout (T10)                  | 🟡 Отдельная выкладка S05 и ролевой smoke приняты; `e23ret001`, retention, внутренний сбор и итоговая приёмка открыты |

## Feature acceptance

- [ ] Every Story closed with spec and code-quality review and fresh local verification.
- [ ] No changes to paid access, merchant credentials, saved reports or LLM retry policy for analytics convenience.
- [ ] External activation has explicit owner inputs and actual network/delivery/financial readback evidence.

## What remains before closure

1. **Сверить доменные KPI и их представление.** Live RBAC (`401`/`403`/`200 no-store`) и карточка счётчика приняты. Остаются [сверка с каноническими источниками и нагрузка на целевой схеме](./S04-business-overview-api.md), а также серверная проверка недоступных, устаревших, оценочных и неизвестных значений [в интерфейсе](./S06-business-dashboard.md).
2. **Accept internal recording independently.** The owner approved retention and named the operator. Rehearse and read back the [retention and restore procedure](./retention-restore-runbook.md) with the actual roles, schedule and backup inventory before running the [recording go/no-go checklist](./S10-verification-rollout.md#internal-recording-gono-go). Start coverage only after capture is verified; report D7 from a complete seven-day window, not from historical guesses or an incomplete cohort.
3. **Вести внешние интеграции отдельно.** Для Telegram назначение уже выбрано: существующие бот и домашний чат Hermes. Нужны приватный маршрут, повторная проверка прав на целевой ревизии, отдельное окно для установки, независимый таймер и подтверждённая доставка тревоги и восстановления без дублей. Браузерная Яндекс Метрика отложена по решению сохранить текущие URL; экспорт S08 отдельно не разрешён. Если вернёмся к ним, понадобятся отдельная приёмка, изолированный публичный origin для SDK и подтверждение обработки офлайн-конверсии для S08.
4. **Закрыть источники и сверку.** Завершить канонические факты продлений, отмен и возвратов в S03. Для S09 подтвердить покрытие расходов на живых данных; не запускать исторический backfill по результатам локального теста.

## Delivery order

```mermaid
flowchart LR
  S01 --> S02 --> S03 --> S04 --> S06
  S01 --> S05
  S02 --> S07
  S03 --> S08
  S03 --> S09
  S05 --> S08
  S06 --> S10
  S07 --> S10
  S08 --> S10
  S09 --> S10
```

Внешняя приёмка остаётся открытой. Утверждённые сроки хранения и выбранный Telegram-чат не заменяют проверку эксплуатации, сетевую проверку SDK, подтверждение PSP или проверку полученного сообщения.
