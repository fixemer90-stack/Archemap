# Astrotype — индекс фич

[Карта проекта](../../PROJECT_INDEX.md) · [План развития](../ROADMAP-v2.md) · [Состояние production](../../README.md#состояние-production) · [Архив](../archive/README.md)

Откройте название фичи, чтобы увидеть её цель, критерии приёмки и список задач. В правой колонке собраны требования, сценарии и материалы проверок. Наличие документа не означает, что функция выпущена. Архивные документы не задают требований к текущей реализации.

## Аккаунт и доступ

| Фича                                                                        | Материалы                                                                                                                                                                                                                                                                                                                                                                        |
| --------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [E2 — Вход и регистрация](./E2-identity/FEATURE.md)                         | [SRS](../SRS/SRS-E2-identity-auth.md) · [Яндекс ID](./E2-identity/S11-yandex-id-button.md)                                                                                                                                                                                                                                                                                       |
| [E6 — Подписка Plus и оплата](./E6-billing-subscriptions/FEATURE.md)        | [SRS](../SRS/SRS-E6-billing-subscriptions.md) · [Сценарий](./E6-billing-subscriptions/WORKFLOW.md) · [API](./E6-billing-subscriptions/API.md) · [Подтверждение оплаты](../architecture/current-payment-confirmation-flow.md) · [Месячная подписка](../architecture/monthly-plus-subscription-contract.md) · [Подключение YooKassa](../deployment/yookassa-production-cutover.md) |
| [E7 — Уровни аккаунта и роли](./E7-account-tier-role-foundation/FEATURE.md) | [SRS](../SRS/SRS-E7-account-tier-role-foundation.md) · [Модель ролей](../architecture/account-tier-role-foundation.md)                                                                                                                                                                                                                                                           |
| [E8 — Права на отчёты](./E8-account-level-report-access/FEATURE.md)         | [SRS](../SRS/SRS-E8-account-level-report-access.md) · [Матрица доступа](../architecture/account-levels-report-access-policy.md)                                                                                                                                                                                                                                                  |
| [E10 — Уточнение данных рождения](./E10-birth-data-refinement/FEATURE.md)   | [SRS](../SRS/SRS-E10-birth-data-refinement.md) · [Сценарий](./E10-birth-data-refinement/WORKFLOW.md)                                                                                                                                                                                                                                                                             |

## Продукты

| Фича                                                                              | Материалы                                                                                                                                                                                                                                                                     |
| --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [E19 — Отчёт Career](./E19-career-report/FEATURE.md)                              | [SRS](../SRS/SRS-E19-career-report.md) · [Дизайн](../design/astrotype_career_report.md) · [Макет](../design/astrotype-career-report-sample.html)                                                                                                                              |
| [E20 — Отключение Career v1](./E20-legacy-career-retirement/FEATURE.md)           | [SRS](../SRS/SRS-E20-legacy-career-retirement.md) · [Сценарий](./E20-legacy-career-retirement/WORKFLOW.md)                                                                                                                                                                    |
| [E22 — Отчёт Child](./E22-child-report/FEATURE.md)                                | [SRS](../SRS/SRS-E22-child-report.md) · [Сценарий](./E22-child-report/WORKFLOW.md) · [API](./E22-child-report/API.md) · [Дизайн](../design/astrotype_child_report_workflow%20%281%29.md) · [План исправлений](./E22-child-report/REMEDIATION-PLAN.md)                         |
| [E25 — Загрузка текста Self](./E25-self-report-text-loading/FEATURE.md)           | [Веб-отчёт](../../frontend/src/components/astrotype-v2/report/V2ReportReader.tsx)                                                                                                                                                                                             |
| [E26 — Содержание отчёта Child](./E26-child-report-narrative-redesign/FEATURE.md) | [SRS](../SRS/SRS-E26-child-report-narrative-redesign.md) · [Приёмка](./E26-child-report-narrative-redesign/ACCEPTANCE.md) · [Обновление отчётов](./E26-child-report-narrative-redesign/S08-narrative-upgrade.md)                                                              |
| [E27 — Нейротаро](./E27-tarot/FEATURE.md)                                         | [SRS](../SRS/SRS-E27-tarot.md) · [Сценарий](./E27-tarot/WORKFLOW.md) · [API](./E27-tarot/API.md) · [Приёмка](./E27-tarot/S11-release.md) · [Открытые проверки](./E27-tarot/ACCEPTANCE-GAPS.md)                                                                                |
| [E28 — Между нами (проект)](./E28-relationships/FEATURE.md)                       | [SRS](../SRS/SRS-E28-relationships.md) · [Сценарий и примеры](./E28-relationships/WORKFLOW.md) · [Приёмка](./E28-relationships/ACCEPTANCE.md)                                                                                                                                 |
| [E29 — Self V3 (выпущено)](./E29-self-v3/FEATURE.md)                              | [SRS](../SRS/SRS-E29-self-v3.md) · [Задачи](./E29-self-v3/tasks/index.md) · [Навигация](./E29-self-v3/NAVIGATION.md) · [Аудит](./E29-self-v3/BASELINE.md) · [Главы](./E29-self-v3/CHAPTERS.md) · [Сборка](./E29-self-v3/WORKFLOW.md) · [Приёмка](./E29-self-v3/ACCEPTANCE.md) |
| [E30 — Self · выпущено](./E30-self-editorial/FEATURE.md)                          | [SRS](../SRS/SRS-E30-self-editorial.md) · [Эксперт и корректура](./E30-self-editorial/S03-technical-proofreading.md) · [SELF-PROVIDER-01](../plans/self-provider-review.md)                                                                                                   |

## Интерфейс и эксплуатация

| Фича                                                                        | Материалы                                                                                                                                                                                                                                  |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [E9 — Изолированное окружение staging](./E9-staging-environment/FEATURE.md) | [Инструкция для staging](../deployment/staging-vps.md)                                                                                                                                                                                     |
| [E21 — Светлая тема](./E21-light-theme/FEATURE.md)                          | [SRS](../SRS/SRS-E21-light-theme.md)                                                                                                                                                                                                       |
| [E23 — Бизнес-мониторинг и аналитика](./E23-business-monitoring/FEATURE.md) | [Метрики](../architecture/business-monitoring-contract.md) · [События](../architecture/analytics-event-registry.md) · [Воронка](./E23-business-monitoring/S11-product-funnel.md) · [Приёмка](./E23-business-monitoring/acceptance-gaps.md) |
| [E24 — Мобильная вёрстка](./E24-mobile-web-optimization/FEATURE.md)         | [SRS](../SRS/SRS-E24-mobile-web-optimization.md)                                                                                                                                                                                           |

## E16 — платформа Self

[Общие требования E16](../SRS/SRS-E16-astrotype-v2-cloud-core.md) · [Архитектура отчёта](../architecture/astrotype-v2-natal-report-architecture.md) · [Выдача расчётов до готовности текста](../architecture/astrotype-v2-deterministic-first-delivery.md)

Внутри E16 используется своя нумерация: например, V2-E2 отвечает за базу данных Self, а E2 — за вход и регистрацию. Self использует общие профили и авторизацию. При наличии данных рождения сервер может рассчитать карту уже при регистрации или заполнении профиля. Расчётная часть доступна в `deterministic_ready`. Соционика, модель А, MBTI и прежние методы API отчётов не входят в контракт Self v2.

### Основа Self

| Фича                                                                             | Материалы                                         |
| -------------------------------------------------------------------------------- | ------------------------------------------------- |
| [V2-E1 — Архитектура и контракты](./E16-v2-e1-architecture-contracts/FEATURE.md) | [Папка фичи](./E16-v2-e1-architecture-contracts/) |
| [V2-E2 — База данных](./E16-v2-e2-database-foundation/FEATURE.md)                | [Папка фичи](./E16-v2-e2-database-foundation/)    |
| [V2-E3 — Адаптер натальной карты](./E16-v2-e3-natal-chart-adapter/FEATURE.md)    | [Папка фичи](./E16-v2-e3-natal-chart-adapter/)    |
| [V2-E4 — Справочники](./E16-v2-e4-reference-data/FEATURE.md)                     | [Папка фичи](./E16-v2-e4-reference-data/)         |
| [V2-E5 — Извлечение фактов](./E16-v2-e5-fact-extraction/FEATURE.md)              | [Папка фичи](./E16-v2-e5-fact-extraction/)        |
| [V2-E6 — Синтез и план глав](./E16-v2-e6-synthesis-outline/FEATURE.md)           | [Папка фичи](./E16-v2-e6-synthesis-outline/)      |

### Сборка и клиенты

| Фича                                                                                            | Материалы                                                                  |
| ----------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| [V2-E7 — Генерация по главам](./E16-v2-e7-modular-llm-generation/FEATURE.md)                    | [Папка фичи](./E16-v2-e7-modular-llm-generation/)                          |
| [V2-E8 — Сборка отчёта](./E16-v2-e8-final-report-assembly/FEATURE.md)                           | [Папка фичи](./E16-v2-e8-final-report-assembly/)                           |
| [V2-E9 — Инфографика и расчёты](./E16-v2-e9-infographics-factual-basis/FEATURE.md)              | [Папка фичи](./E16-v2-e9-infographics-factual-basis/)                      |
| [V2-E10 — API и фоновые задачи](./E16-v2-e10-api-async-runtime/FEATURE.md)                      | [Маршруты Self](./E16-v2-e10-api-async-runtime/S06-frontend-v2-routing.md) |
| [V2-E11 — Веб-версия отчёта](./E16-v2-e11-web-responsive-reader/FEATURE.md)                     | [Папка фичи](./E16-v2-e11-web-responsive-reader/)                          |
| [V2-E12 — План Android-клиента](./E16-v2-e12-android-mvp-path/FEATURE.md)                       | [Папка фичи](./E16-v2-e12-android-mvp-path/)                               |
| [V2-E13 — Решение по десктопному клиенту](./E16-v2-e13-desktop-thin-client-decision/FEATURE.md) | [Папка фичи](./E16-v2-e13-desktop-thin-client-decision/)                   |

### Качество и выпуск

| Фича                                                                                      | Материалы                                                                                                                                                                                                         |
| ----------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [V2-E14 — Проверки и выпуск](./E16-v2-e14-qa-smoke-rollout/FEATURE.md)                    | [Папка фичи](./E16-v2-e14-qa-smoke-rollout/)                                                                                                                                                                      |
| [V2-E15 — Подключение языковой модели](./E16-v2-e15-llm-runtime-integration/FEATURE.md)   | [Сценарий](./E16-v2-e15-llm-runtime-integration/WORKFLOW.md) · [API](./E16-v2-e15-llm-runtime-integration/API.md)                                                                                                 |
| [V2-E16 — Глубина текста](./E16-v2-e16-narrative-depth-quality/FEATURE.md)                | [Требования к тексту](../architecture/astrotype-v2-narrative-depth-contract.md)                                                                                                                                   |
| [V2-E17 — Связь глав с фактами карты](./E16-v2-e17-section-evidence-grounding/FEATURE.md) | [Сценарий](./E16-v2-e17-section-evidence-grounding/WORKFLOW.md) · [Инструкция](./E16-v2-e17-section-evidence-grounding/RUNBOOK.md) · [Основания глав](../architecture/astrotype-v2-section-evidence-grounding.md) |
| [V2-E18 — Главная, кабинет и тарифы](./E16-v2-e18-product-surface-redesign/FEATURE.md)    | [Главная](../design/astrotype-v2-homepage-sample.html) · [Кабинет](../design/astrotype-v2-dashboard-sample.html) · [Тарифы](../design/astrotype-v2-billing-sample.html)                                           |

## Иерархия

```
docs/features/
├── <feature-id>-<slug>/
│   ├── FEATURE.md          # Описание фичи: ценность, критерии, зависимости
│   ├── S01-<slug>.md       # Story 1
│   ├── S02-<slug>.md       # Story 2
│   └── ...
```

## Feature (FEATURE.md)

Фича = конкретная ценность для пользователя или платформы. Содержит:

- **Цель**: что даёт эта фича
- **Критерии приёмки**: что считается «сделано»
- **Зависимости**: от каких фич зависит
- **Stories**: список со ссылками

## Story (S01-*.md)

Story = атомарный шаг реализации. Содержит:

- **Контекст**: зачем этот шаг нужен
- **Что сделать**: конкретные изменения
- **Файлы**: какие файлы затрагиваются
- **Критерии приёмки**: что проверяем
- **Статус**: `⬜ Не начато` / `🟡 В процессе` / `✅ Готово`

## Правила

1. Без документации — нет кода. Каждый PR должен ссылаться на Story.
2. Story не делается «частично» — либо все критерии выполнены, либо Story не закрыта.
3. Фича закрывается только когда все Stories выполнены.
4. Добавьте прямую ссылку на новый `FEATURE.md` в этот индекс и в [карту проекта](../../PROJECT_INDEX.md). В самой фиче оставьте ссылки обратно на оба индекса.
