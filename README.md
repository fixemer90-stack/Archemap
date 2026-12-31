<div align="center">
  <h1>Astrotype</h1>
  <p>Персональные астрологические отчёты, Нейротаро и личный дневник.</p>
  <p><a href="https://astrotype.ru">Открыть Astrotype</a> · <a href="#быстрый-старт">Быстрый старт</a> · <a href="#документация">Документация</a></p>
  <a href="https://github.com/fixemer90-stack/Archemap/actions/workflows/ci.yml"><img alt="CI на main" src="https://img.shields.io/github/actions/workflow/status/fixemer90-stack/Archemap/ci.yml?branch=main&label=CI"></a>
</div>

## Продукт

| Раздел                                               | Что в нём есть                                                                                                                                                                                                          |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Self](docs/SRS/SRS-E16-astrotype-v2-cloud-core.md)  | Натальная карта, пояснения и персональный текст отчёта. Базовые расчёты доступны до завершения текста. Активный Self не включает соционику или MBTI.                                                                    |
| [Career](docs/features/E19-career-report/FEATURE.md) | Профессиональные направления по результатам анкеты, отчёт в вебе и PDF. Доступ по Plus или ранее сохранённому праву на Career.                                                                                          |
| [Child](docs/features/E22-child-report/FEATURE.md)   | Отчёт для взрослого о взаимодействии с ребёнком, рекомендации с учётом возраста и PDF. Действуют правила Plus и отдельные правила приватности.                                                                          |
| [Нейротаро](docs/features/E27-tarot/FEATURE.md)      | Карта дня, расклад на вопрос и личный дневник с заметками и избранным. У карты дня и расклада отдельные суточные лимиты, которые обновляются в 00:00 МСК. При технической ошибке можно повторить трактовку тех же карт. |
| Love                                                 | На сайте — «Скоро». [«Между нами» · E28](docs/features/E28-relationships/FEATURE.md) — проект разбора двух карт для работы, дружбы, семьи и романтических отношений.                                                    |

Базовый Self и Нейротаро доступны после входа без Plus; для персональной трактовки в Нейротаро нужны данные рождения. [Матрица доступа](docs/architecture/account-levels-report-access-policy.md) описывает права на продукты, а [документация по оплате](docs/features/E6-billing-subscriptions/FEATURE.md) — месячную подписку, продление и отмену. Наличие Plus и платёжной интеграции не означает, что оформление новой покупки сейчас открыто.

## Состояние production

Срез проверен 19 декабря 2026 года (UTC). Наличие кода в `main`, включённый сценарий и полная приёмка — разные вещи.

- **Вход:** почта и пароль, подтверждение почты, восстановление пароля и Яндекс ID. Фирменная кнопка Яндекс ID есть на входе и на первом шаге регистрации. Проверен переход к Яндексу; это не подтверждение полного прохода с возвратом.
- **Уточнение данных рождения:** включено в API и сборке фронтенда. Полная производственная приёмка, включая контроль 24-часовой границы, не закрыта: [E10](docs/features/E10-birth-data-refinement/FEATURE.md).
- **Оплата:** новый checkout выключен. Это не меняет уже выданные права и не означает, что схема подписки или интеграция YooKassa удалены.
- **Child:** флаг продукта включён; [версия текста V10](docs/features/E26-child-report-narrative-redesign/ACCEPTANCE.md) выпущена без перегенерации сохранённых отчётов. Полный операционный допуск E22 остаётся открытым.
- **Нейротаро:** включены чтение и генерация. В [протоколе выпуска](docs/features/E27-tarot/S11-release.md) перечислены проверки и оставшиеся пункты, включая доставку оповещений.
- **Бизнес-обзор:** `/admin/business` защищён серверной проверкой прав. Включены сбор и чтение показателей привлечения; это не означает полную приёмку [продуктовой воронки](docs/features/E23-business-monitoring/S11-product-funnel.md). Загрузки главной не равны уникальным браузерам. [Карточка Нейротаро](docs/features/E23-business-monitoring/S06-business-dashboard.md) показывает сохранённые расклады и исходы попыток за 24 часа, текущую и просроченную очередь. Это не счётчик открытий карты дня и не автоматическое оповещение. На проде проверены чтение данных приложением и отказ гостю и обычному аккаунту; отображение под администратором отдельно не проверено.
- **Мобильный веб:** в отчёте Self подписи домов не разрываются; до 360 CSS px описание занимает всю ширину карточки. Проверки выполнены в Chromium, не в iOS Safari.

При частичной выкладке API, фронтенд и фоновые процессы могут работать на разных ревизиях. `main`, зелёный CI и общий `.deploy-sha` не доказывают, какая сборка обслуживает запросы. См. [журнал выкладок](PATCHLOG.md) и [инструкцию для production](docs/deployment/production-vps.md).

## Архитектура

Приложение — веб-клиент Next.js 16 / React 19 и API FastAPI на Python 3.12. Авторизация, профили и права доступа общие; Self, Career, Child и Нейротаро — отдельные модули. PostgreSQL хранит расчёты, отчёты и дневники; Redis обслуживает фоновые задачи и временные данные. Celery выполняет фоновые задачи, Beat запускает периодические проверки, а для уточнения данных рождения предусмотрен отдельный воркер очереди `birth-data-monitor`.

```mermaid
graph LR
    Web[Next.js] --> API[FastAPI]
    API --> Products[Self / Career / Child / Нейротаро]
    API --> Platform[Вход / профили / доступ / оплата]
    Products --> DB[(PostgreSQL)]
    Platform --> DB
    Products --> Queue[(Redis)]
    Beat[Celery Beat] --> Queue
    Queue --> Worker[Celery workers]
    Worker --> Model[Провайдер модели]
    Worker --> DB
```

В Self сервер сначала сохраняет натальную карту, факты и синтез. Модель пишет главы на основе этих данных; не рассчитывает карту и не выдаёт права доступа. Базовый отчёт можно просматривать, пока формируется текст. В Нейротаро карты сохраняются до обращения к модели. Старые артефакты и совместимые пути не считаются основным интерфейсом; [E20](docs/features/E20-legacy-career-retirement/FEATURE.md) отдельно отслеживает ограничения генерации Career v1 и условия удаления старых путей. Стратегия тонких клиентов описана в [архитектуре](docs/architecture/astrotype-v2-cloud-core-mobile-desktop-strategy.md); это не список выпущенных приложений.

## Быстрый старт

Нужны доступ к репозиторию, Docker и Docker Compose. Используйте отдельное локальное окружение и синтетические данные; `docker-compose.yml` не предназначен для production.

```bash
git clone git@github.com:fixemer90-stack/Archemap.git
cd Archemap
docker compose up -d --build
docker compose ps
curl -fsS http://localhost:8000/api/v1/health
```

- Веб: `http://localhost:3000`; API: `http://localhost:8000`; Swagger UI в локальном режиме: `http://localhost:8000/docs`.
- Compose запускает PostgreSQL, Redis, API, фронтенд, основной воркер, Beat и воркер уточнения данных. API применяет локальные миграции при старте.
- Это базовый запуск, не копия боевых флагов: локальный выбор провайдера модели по умолчанию — `mock`, генерация текста (`LLM_ENABLED`) и checkout по умолчанию выключены. Настройки см. в [`.env.example`](.env.example) и [`docker-compose.yml`](docker-compose.yml); возможности, требующие дополнительных сервисов или флагов, описаны в документации соответствующих фич.
- Диагностика: `docker compose logs -f backend worker scheduler frontend`. `docker compose down` останавливает стек; `docker compose down -v` удаляет локальные данные в томах.

### Разработка и проверки

Без Docker для API нужны Python 3.12, `uv`, доступные PostgreSQL и Redis. Задайте локальные `DATABASE_URL` и `REDIS_URL` по [`.env.example`](.env.example). Для асинхронных сценариев поднимите также воркеры и планировщик по конфигурации Compose. Для фронтенда используйте Node.js 24, как в Dockerfile; CI сейчас использует Node.js 20.

```bash
# Backend, из backend/
uv sync --locked --extra dev
EMAIL_PROVIDER=console uv run alembic upgrade head
EMAIL_PROVIDER=console uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```bash
# Frontend, из frontend/
npm ci
npm run dev
```

```bash
# Проверки API, из backend/
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest tests/unit -q
```

```bash
# Проверки интерфейса, из frontend/
npm run lint
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

[CI](.github/workflows/ci.yml) проверяет backend и frontend, OpenAPI/AsyncAPI, правила оповещений Child, зависимости и сборку образов. Playwright охватывает несколько продуктов и общие сценарии, не только Career. Для Нейротаро есть [отдельный прогон](backend/scripts/ci-e27.sh) с PostgreSQL, Redis и миграциями. Обычный push не означает выкладку на production: [workflow сборки образов](.github/workflows/build-push-deploy.yml) отделён от [ручной заглушки](.github/workflows/deploy.yml).

## Документация

| Где искать                                                                                                                                                        | Что там                                                       |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| [Карта проекта](PROJECT_INDEX.md)                                                                                                                                 | Маршруты, модули, фоновые задачи и точки входа в код          |
| [Индекс фич](docs/features/README.md) · [Roadmap](docs/ROADMAP-v2.md)                                                                                             | Текущие задачи, границы фич и статусы приёмки                 |
| [Self: архитектура](docs/architecture/astrotype-v2-c4-architecture.md) · [Генерация отчёта](docs/architecture/astrotype-v2-natal-report-architecture.md)          | Как строятся и сохраняются расчёты и главы                    |
| [Self V3](docs/features/E29-self-v3/FEATURE.md) · [Главы](docs/features/E29-self-v3/CHAPTERS.md) · [Качество текста](docs/features/E30-self-editorial/FEATURE.md) | E30 выпущена: экспертный анализ, корректура и PDF             |
| [Вход и регистрация](docs/features/E2-identity/FEATURE.md) · [Правила доступа](docs/architecture/account-levels-report-access-policy.md)                          | Авторизация, сессии, Free, Plus и прежние права               |
| [Нейротаро: требования](docs/SRS/SRS-E27-tarot.md) · [Выпуск и приёмка](docs/features/E27-tarot/S11-release.md)                                                   | Расклады, карта дня, дневник, ограничения и открытые проверки |
| [Бизнес-мониторинг](docs/features/E23-business-monitoring/FEATURE.md) · [Метрики и приватность](docs/architecture/business-monitoring-contract.md)                | Защищённые агрегаты и условия включения источников            |
| [OpenAPI](contracts/openapi.yaml) · [AsyncAPI](contracts/asyncapi.yaml)                                                                                           | Контракты API и событий в репозитории                         |
| [Журнал выкладок](PATCHLOG.md) · [Production](docs/deployment/production-vps.md)                                                                                  | Протоколы выпуска, эксплуатация и откат                       |
| [Архив](docs/archive/README.md)                                                                                                                                   | Исторические материалы; не действующие контракты              |

Код API и продуктовых модулей — в `backend/app/`, фоновые задачи — в `backend/workers/`, веб-интерфейс — в `frontend/src/`.

## Лицензия

MIT — см. [LICENSE](LICENSE).
