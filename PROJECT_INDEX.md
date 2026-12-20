# Astrotype — карта проекта

[Запуск](README.md#быстрый-старт) · [Состояние production](README.md#состояние-production) · [План развития](docs/ROADMAP-v2.md) · [Индекс фич и задач](docs/features/README.md) · [Журнал выкладок](PATCHLOG.md)

Здесь собраны точки входа в код. Чтобы разобраться в конкретном сценарии, начните со страницы в [Next.js](frontend/src/app), затем откройте клиент запроса и серверный обработчик из таблицы. Для долгих операций проверьте также задачу Celery.

## Продукты и маршруты

Все пути API ниже указаны относительно `/api/v1`. Префикс задаёт [FastAPI](backend/app/main.py), а [реестр маршрутов](backend/app/api/v1/__init__.py) показывает, какие обработчики подключены. `v2` в названии Self — версия отчёта, а не новый префикс API.

| Продукт и веб-страницы                                                                   | Клиент и API                                                                                                               | Фоновая задача и требования                                                                                                                                                          |
| ---------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Self: `/products/self` → `/report/v2/[profileId]`                                        | [Клиент](frontend/src/lib/api/astrotype-v2.ts) · [API](backend/app/modules/astrotype_v2/router.py) `/astrotype-v2/reports` | [Задача Self](backend/workers/tasks/astrotype_v2.py) · [E16](docs/SRS/SRS-E16-astrotype-v2-cloud-core.md)                                                                            |
| Career: `/products/career` → `/products/career/report/[reportId]`                        | [Клиент](frontend/src/lib/api/career.ts) · [API](backend/app/modules/career/router.py) `/career`                           | [Задача Career](backend/workers/tasks/career.py) · [E19](docs/features/E19-career-report/FEATURE.md)                                                                                 |
| Child: `/products/child` → `/reports/child/[reportId]`                                   | [Клиент](frontend/src/lib/api/child.ts) · [API](backend/app/modules/child/router.py) `/child`                              | [Задача Child](backend/workers/tasks/child.py) · [E22](docs/features/E22-child-report/FEATURE.md) · [Текст отчёта E26](docs/features/E26-child-report-narrative-redesign/FEATURE.md) |
| Нейротаро: `/products/tarot`, `/products/tarot/profile`, `/products/tarot/readings/[id]` | [Клиент](frontend/src/lib/tarot.ts) · [API](backend/app/modules/tarot/router.py) `/tarot`                                  | [Задача Нейротаро](backend/workers/tasks/tarot.py) · [E27](docs/features/E27-tarot/FEATURE.md) · [Приёмка](docs/features/E27-tarot/S11-release.md)                                   |

- **Self:** адрес страницы содержит идентификатор профиля. Для чтения результата нужен `report_id`, а для проверки задания — `generation_id`. Не подставляйте один идентификатор вместо другого.
- **Career:** [анкета](backend/app/modules/career/questionnaire.py), [подбор ролей](backend/app/modules/career/role_matching.py) и [текст](backend/app/modules/career/narrative.py) принадлежат модулю Career. Текущий отчёт запрашивается через `GET /career/reports/current`.
- **Child:** `/child/children` относится к профилям детей, `/child/reports` — к отчётам для взрослого. Возрастные обновления и история версий привязаны к отчёту. [Компоненты отчёта](frontend/src/components/child-report).
- **Нейротаро:** у карты дня (`POST /tarot/daily`) и расклада (`POST /tarot/readings`) разные лимиты. При технической ошибке повторяют трактовку уже сохранённых карт через `POST /tarot/readings/{reading_id}/retry`. Дневник: `GET /tarot/journal` и [компоненты интерфейса](frontend/src/components/tarot).
- **Love:** `/products/love` — страница «Скоро», а не готовый отчёт.

## Как формируется Self

Сервер рассчитывает натальную карту без участия языковой модели. Соционика и MBTI не входят в Self v2. Расчётную часть можно читать, пока готовится текст. См. [архитектуру отчёта](docs/architecture/astrotype-v2-natal-report-architecture.md) и [порядок выдачи результата](docs/architecture/astrotype-v2-deterministic-first-delivery.md).

1. [Управление генерацией](backend/app/modules/astrotype_v2/api_runtime.py) связывает запрос `POST /astrotype-v2/reports` с профилем, заданием и отчётом. Статус задания: `GET /astrotype-v2/reports/generations/{generation_id}`.
2. [Адаптер карты](backend/app/modules/astrotype_v2/chart_adapter.py) и [сохранение расчёта](backend/app/modules/astrotype_v2/chart_persistence.py) дают исходные данные для [извлечения фактов](backend/app/modules/astrotype_v2/fact_extractor.py), [синтеза](backend/app/modules/astrotype_v2/synthesis.py) и [плана глав](backend/app/modules/astrotype_v2/outline.py).
3. Для каждой главы сервер [подбирает входные данные](backend/app/modules/astrotype_v2/segment_inputs.py), [запрашивает текст](backend/app/modules/astrotype_v2/llm_segments.py) и [проверяет ответ](backend/app/modules/astrotype_v2/segment_validation.py). Если глава не опирается на карту, сначала проверьте [основания для этой темы](docs/architecture/astrotype-v2-section-evidence-grounding.md).
4. [Сборщик](backend/app/modules/astrotype_v2/report_assembler.py) формирует результат. В ответе `GET /astrotype-v2/reports/{report_id}` главы находятся в `report.narrative_payload.sections`. При расхождении сравните их с [веб-отчётом](frontend/src/components/astrotype-v2/report/V2ReportReader.tsx) и [рендерером PDF](backend/app/modules/astrotype_v2/pdf.py).

### Где осталась прежняя реализация

Маршрут `/report/[profileId]`, [общий API отчётов](backend/app/modules/reports/router.py), [старый генератор текста](backend/app/modules/report_narratives) и [наборы правил Self и Career](backend/rules) относятся к прежней схеме. [Старая диаграмма потока данных](docs/architecture/report-generation-data-flow.md) описывает именно её. Для нового Career используйте `/career/reports`, а не `/reports/generate` с `product=career`. Ограничения на запись и условия удаления старых путей описаны в [E20](docs/features/E20-legacy-career-retirement/FEATURE.md).

## Общие сервисы

[Веб-клиент](frontend/src/lib/api-client.ts) обращается к API по относительным путям. [Правила Next.js](frontend/next.config.ts) направляют запросы `/api/*` на сервер. Для браузерной сессии используются HttpOnly cookies.

| Сценарий                                                                                  | Где искать                                                                                                                                                                                                                                      |
| ----------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Главная `/`, кабинет `/dashboard`, настройки `/settings`                                  | [Страницы](frontend/src/app) · [Пользователь](backend/app/modules/users) · [Профили](backend/app/modules/profiles) · [Карты](backend/app/modules/charts)                                                                                        |
| `/login`, `/register`, `/verify`, `/auth/callback`, `/forgot-password`, `/reset-password` | [Авторизация](backend/app/modules/auth) · [Яндекс ID](docs/features/E2-identity/FEATURE.md) · [Уведомления](backend/app/modules/notifications)                                                                                                  |
| Уточнение данных рождения                                                                 | [Клиент](frontend/src/lib/api/birth-data-refinement.ts) · [Задачи пересчёта](backend/workers/tasks/profile_refinement.py) · [Условия приёмки E10](docs/features/E10-birth-data-refinement/FEATURE.md)                                           |
| Доступ к продуктам                                                                        | [Политика доступа](docs/architecture/account-levels-report-access-policy.md) · [Проверка прав](backend/app/modules/authorization) · [Каталог](backend/app/modules/catalog)                                                                      |
| `/subscriptions` перенаправляет на `/billing`                                             | [Подписки](backend/app/modules/subscriptions) · [Биллинг](backend/app/modules/billing) · [Платежи](backend/app/modules/payments) · [Подтверждение оплаты](docs/architecture/current-payment-confirmation-flow.md)                               |
| `/admin/business`                                                                         | [Клиент](frontend/src/lib/api/admin-business.ts) · [Защищённый API](backend/app/modules/admin/router.py) · [Сбор событий](backend/app/modules/analytics/collector.py) · [Определения метрик](docs/architecture/business-monitoring-contract.md) |

Проверяйте право на продукт отдельно от возможности оформить новую покупку. Базовый Self и Нейротаро не требуют Plus. Для Career учитывается также ранее выданное право на этот продукт. Доступ к HTML-странице админки не доказывает доступ к данным `GET /admin/business/overview`.

## Разработка и эксплуатация

- **Сервер:** [Python и зависимости FastAPI](backend/pyproject.toml), [настройки](backend/app/config.py), [миграции PostgreSQL](backend/alembic/versions), [Celery](backend/workers/celery_app.py), [провайдеры модели](backend/app/modules/llm).
- **Интерфейс:** [Next.js и React](frontend/package.json), [компоненты](frontend/src/components), [мобильная вёрстка](docs/features/E24-mobile-web-optimization/FEATURE.md), [загрузка текста Self](docs/features/E25-self-report-text-loading/FEATURE.md).
- **Контракты:** [OpenAPI](contracts/openapi.yaml), [AsyncAPI](contracts/asyncapi.yaml), [схема данных Self](docs/architecture/astrotype-v2-database-design.md). Для конкретной операции сверяйте метод и путь с роутером модуля.
- **Локальный запуск:** из корня `docker compose up -d --build`, затем `docker compose ps` и `curl -fsS http://localhost:8000/api/v1/health`. Проверьте также `http://localhost:3000/api/v1/health` через фронтенд. В [Compose](docker-compose.yml) помимо `backend`, `frontend`, `postgres` и `redis` есть `worker`, `scheduler` и `refinement-monitor`. По умолчанию `LLM_ENABLED=false`, `LLM_PROVIDER=mock`. Значения из [примера конфигурации](.env.example) не описывают production.
- **Проверки:** [команды из README](README.md#разработка-и-проверки), [тесты API](backend/tests), [проверки интерфейса](frontend/scripts), [Playwright](frontend/tests/e2e), [отдельный прогон Нейротаро](backend/scripts/ci-e27.sh). Для интеграционных тестов используйте изолированные PostgreSQL и Redis.
- **Выпуск:** [CI](.github/workflows/ci.yml) проверяет код и сборку, но не подтверждает выкладку. Для проверки работающих версий и отката используйте [инструкцию для production](docs/deployment/production-vps.md). [Архив](docs/archive/README.md) хранит историю и не задаёт требований к новой реализации.
