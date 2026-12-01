# E23: Business monitoring and privacy-safe acquisition analytics

**Цель (SMART):** завершить S01–S10 проверяемыми срезами: owner-only business dashboard, typed atomic events, quality/cost visibility и default-off external analytics с отдельной live приёмкой.

Статус: 🟡 E23 не закрыта. В production принят собственный счётчик главной S05 (`e7811dd`, отдельная выкладка поверх `a70372a`) и подтверждён доступ к защищённому обзору. Схема — `e23d7b001`; внутренний сбор доменных событий, алерты, внешняя атрибуция и экспорт в Яндекс выключены. [Удержание и восстановление данных](./retention-restore-runbook.md) и [доставка через существующего бота Hermes](./S07-aggregation-alerts.md) проверены локально и на продакшен не выложены. См. [проверку продакшена и оставшиеся разрывы](./acceptance-gaps.md).

[Пошаговое включение мониторинга на проде](production-activation.md): что уже проверено, что осталось, критерии каждого шага и откат.

## Какие показатели сделали и чего не хватает

Срез на 1 декабря 2026 года. «Есть код» не означает «собирает данные на проде». Под «запуском E23» здесь понимаем внутренний сбор для `/admin/business`, без внешних отправок.

| Показатель | Что уже сделали | Что нужно, чтобы заработало или считалось принятым |
| --- | --- | --- |
| Загрузки главной | **Работает на проде.** Собственный счётчик загрузок документа, не уникальных посетителей. | Для запуска ничего. Не подменять им число посетителей или конверсию. [S05](S05-consent-attribution-metrica.md). |
| Всего создано аккаунтов | **Работает на проде.** Запрос к текущим строкам аккаунтов за выбранный период, без удалённых аккаунтов и без разбивки по способу. | Для запуска ничего. Не считать его журналом всех регистраций: туда могут попасть тестовые аккаунты. |
| Регистрации по e-mail / OAuth (Яндекс) / неизвестному способу; подтверждения аккаунта | Источники событий и сводка реализованы; цепочка e-mail → очередь → сводка доказана на стенде. **На проде разбивка выключена.** | Выполнить шаги 1–5 [запуска](production-activation.md). Сверить e-mail и OAuth отдельно с фактами регистрации в первом полностью покрытом периоде; не восстанавливать способ по наличию e-mail у аккаунта. [S03](S03-authoritative-producers.md), [S04](S04-business-overview-api.md). |
| Активация D7 | Есть расчёт: доля зарегистрированных, чей первый доступный Self-отчёт появился в течение 168 часов. **Прод не принят.** | Включить сбор, дождаться зрелой полностью покрытой когорты, сверить исходные регистрации и факт доступности Self с расчётом. Неполное окно не считать нулём. [S04](S04-business-overview-api.md). |
| Отчёты: запрошены, готовы, частичные, ошибки | События жизненного цикла и агрегаты реализованы. **Прод не принят.** | После запуска сверить естественные события Self, Career и Child с состояниями отчётов и показателями админки. Не запускать новую платную генерацию только ради smoke. [S03](S03-authoritative-producers.md), [S06](S06-business-dashboard.md). |
| Оплата: создания checkout и исходы; подтверждённые платежи live/test/unknown; поступления по валютам; активный Plus | Код внутренней сводки есть. Первичное подтверждение Plus опирается на канонический источник; суммы и активный Plus могут оставаться неполными. **Прод не принят.** | После запуска сверить с существующими платежами и правами доступа, подтвердить режимы и суммы по источнику. Не создавать проверочную оплату. Для подтверждённых продлений и возвратов нужен дополнительный источник и сверка; MRR не сертифицирован. [S03](S03-authoritative-producers.md), [S04](S04-business-overview-api.md). |
| Расходы LLM и покрытие себестоимости | Локальные расчёты и проверки покрытия есть; в основной сводке показатели не подключены. | Сверить тарифы и полноту данных, разделить наблюдаемое, оценку и неизвестное, затем подключить и принять отображение. Это не результат переключения флага сбора. [S09](S09-cost-coverage-backfill.md), [S06](S06-business-dashboard.md). |
| Операционные алерты и дайджест в Telegram | Код и репетиция есть, **доставка на проде не принята**. | Отдельный выпуск: приватный канал до Hermes, независимая проверка его доступности, подтверждённые тревога и восстановление в чате без дублей. Не входят во включение внутренних показателей. [S07](S07-aggregation-alerts.md). |
| Внешняя атрибуция, Метрика и экспорт конверсий в Яндекс | Экспорт проверен на имитации API; SDK не установлен, **экспорт выключен**. Это не то же самое, что внутренний подсчёт входов через Яндекс OAuth. | Не включать вместе с E23. Нужны отдельное решение, правила согласия, утверждённые счётчик и цель, подтверждение обработки конверсии, а не только ответа на загрузку. [S05](S05-consent-attribution-metrica.md), [S08](S08-yandex-conversion-export.md). |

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
