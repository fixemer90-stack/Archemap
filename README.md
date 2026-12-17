<div align="center">
  <h1>Astrotype</h1>
  <p><strong>Персональные отчёты Self, Career и Child, Нейротаро и личный дневник.</strong></p>

  <p>
    <a href="https://github.com/fixemer90-stack/Archemap/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/fixemer90-stack/Archemap/ci.yml?branch=main&label=CI&style=for-the-badge"></a>
    <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white">
    <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115+-009688?style=for-the-badge&logo=fastapi&logoColor=white">
    <img alt="Next.js" src="https://img.shields.io/badge/Next.js-16-000000?style=for-the-badge&logo=nextdotjs&logoColor=white">
    <img alt="React" src="https://img.shields.io/badge/React-19-61DAFB?style=for-the-badge&logo=react&logoColor=111111">
    <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white">
  </p>

  <p>
    <a href="#-быстрый-старт">Быстрый старт</a> ·
    <a href="#-продукт">Продукт</a> ·
    <a href="#-архитектура">Архитектура</a> ·
    <a href="#-документация">Документация</a> ·
    <a href="PATCHLOG.md">Patch log</a>
  </p>
</div>

---

## ✨ Что такое Astrotype

Astrotype — веб-платформа персональных астрологических отчётов. Self показывает натальную карту и пояснения, Career помогает исследовать профессиональные направления, а Child подсказывает взрослому, как выстраивать взаимодействие с ребёнком. В Нейротаро можно задать вопрос, открыть карту дня и вернуться к сохранённым трактовкам в личном дневнике.

Базовый Self и Нейротаро доступны после входа без подписки Plus. Career и Child доступны по правилам Plus; сохранённое право на Career проверяется отдельно. Love не выпущен. [Правила доступа](docs/architecture/account-levels-report-access-policy.md).

Ключевой принцип проекта: расчёты остаются проверяемыми и объяснимыми. LLM не рассчитывает натальную карту, scores или доступ пользователя — она пишет нарратив только поверх сохранённых deterministic/evidence‑backed данных.

### Self v2 generation pipeline

```text
birth/profile data → deterministic_ready foundation → async DeepSeek LLM segments → complete report → UI / PDF
```

---

## 🧭 Продукт

| Вертикаль                                           | Что получает пользователь                                                                                    | Статус                                                                  |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| **Astrotype Self v2**                               | Натальная карта, deterministic foundation, responsive reader и evidence‑backed LLM‑нарратив без соционики    | ✅ Работает в production                                                |
| **Astrotype Career**                                | Questionnaire, 12 deterministic Career Dimensions, роли/траектории, async narrative, responsive reader и PDF | ✅ Работает в production для Plus/grandfathered access                  |
| **Monthly Plus**                                    | Месячный период доступа, renewal, cancel/resume, expiry/past-due состояния и управляемый billing UI          | ✅ Работает в production                                                |
| **Astrotype Child**                                 | Профиль взаимодействия взрослого с ребёнком, возрастные подсказки и PDF                                      | Часть сценариев принята на проде; полный операционный допуск E22 открыт |
| **[Нейротаро](docs/features/E27-tarot/FEATURE.md)** | Расклад на вопрос, карта дня, 78 авторских иллюстраций с увеличением, дневник с заметками и избранным        | Генерация включена; полная приёмка открыта                              |
| **Уточнение данных рождения**                       | Уточнение времени и места рождения, история версий и пересчёт                                                | Реализовано; отключено на проде                                         |
| **Legacy compatibility**                            | Исторические generic Self/Career артефакты и маршруты до контролируемого retirement                          | 🟡 E20 retirement ещё не выполнен                                       |
| **Astrotype Love**                                  | Отчёт о совместимости                                                                                        | Не выпущен                                                              |

### Текущее production-состояние

- Публичный web/API: `https://astrotype.ru`.
- Светлая, тёмная и системная темы выпущены; доработка расчётных графиков ведётся в [E21](docs/features/E21-light-theme/FEATURE.md).
- Адаптивный веб-интерфейс [E24](docs/features/E24-mobile-web-optimization/FEATURE.md) и индикатор текста с широкой раскладкой Self [E25](docs/features/E25-self-report-text-loading/FEATURE.md) выпущены. Приёмка E24 не покрывала iOS Safari.
- Уточнение данных рождения отключено на проде. Наличие кода в `main` не означает, что флаг включён.
- Внутренняя сводка `/admin/business` защищена серверной проверкой доступа. Счётчик загрузок главной работает отдельно. Код продуктовой воронки [E23.S11](docs/features/E23-business-monitoring/S11-product-funnel.md) в `main`; полноценный сбор и приёмка на проде ещё не выполнены. Загрузки главной не равны уникальным браузерам.
- Полная история production rollout, backup и rollback anchors ведётся в [`PATCHLOG.md`](PATCHLOG.md).
- Для [Child](docs/features/E26-child-report-narrative-redesign/FEATURE.md) выпущена версия V10. Ранее сохранённые отчёты не перегенерировались.
- В [Нейротаро](docs/features/E27-tarot/FEATURE.md) работают и чтение, и генерация. [Протокол приёмки](docs/features/E27-tarot/S11-release.md) отдельно фиксирует проверенные сценарии и открытые вопросы, включая качество трактовок.
- При частичной выкладке версии API, фронтенда и фоновых процессов могут различаться. Сверяйте метки работающих контейнеров с `PATCHLOG.md`, а не только с `main` или общим `.deploy-sha`.

### Как работает Нейротаро

- Один расклад на вопрос и одна карта дня доступны независимо друг от друга. Оба лимита обновляются в полночь по Москве. Открытие дневника или страницы не расходует лимит.
- На вопрос можно получить одну карту или выбрать три карты по схеме «Ситуация» либо «Отношения». При точном повторе вопроса можно открыть последний такой расклад. Новый расклад требует подтверждения и свободного лимита.
- Сервер выбирает и сохраняет карты до обращения к модели. Трактовка учитывает позиции, ориентацию карт, авторский справочник и натальную карту. После технической ошибки можно повторить трактовку без замены карт.
- В дневнике можно найти старую запись, добавить её в избранное и оставить заметку. Личные заметки и изображения карт не передаются модели.

### Как строится отчёт Self v2

- Расчёт строится от исходных данных рождения и астрологических объектов.
- Каждый вывод имеет `evidence trail`: chart rows → facts → synthesis → section evidence ids.
- Self v2 natal‑only: соционика, Model A, information functions и MBTI не входят в активный Self v2 отчёт.
- Технические детали доступны, но не превращаются в отдельный dashboard: deterministic foundation — первый полезный экран, LLM‑нарратив догружается позже.
- LLM‑слой пишет валидируемые personality sections поверх persisted facts/synthesis/outline, но не рассчитывает карту и не добавляет факты.

---

## 🖼️ UX отчётов

Self v2 работает как progressive report, а не debug view и не ожидание пустого экрана.

Порядок пользовательского восприятия:

1. **Deterministic foundation** — карта, ASC/MC/chart ruler, планеты, дома, аспекты, балансы, акценты домов.
2. **Факты и синтез** — evidence‑backed natal facts, темы, tensions/resources/growth vectors.
3. **Статус нарратива** — `narrative_generating` / `partial` / `complete` без скрытия базовых расчётов.
4. **LLM‑главы** — core pattern, perception/mind, emotions, agency/desire, relationships/intimacy, growth vector.
5. **Компактная техническая база** — calculation details остаются доступны, но не выглядят как отдельный dashboard.

Career использует отдельный pipeline: questionnaire → deterministic Career Dimensions → resolver → archetypes/roles/paths → асинхронные narrative sections → единый persisted payload для web reader и PDF. Child формирует отдельный отчёт о взаимодействии взрослого с ребёнком; его расчёты, состояние сборки и правила приватности описаны в [E22](docs/features/E22-child-report/FEATURE.md).

Подробнее:

- [`docs/architecture/astrotype-v2-c4-architecture.md`](docs/architecture/astrotype-v2-c4-architecture.md)
- [`docs/design/astrotype-v2-infographic-db-report-sample.html`](docs/design/astrotype-v2-infographic-db-report-sample.html)
- [`docs/features/E16-v2-e11-web-responsive-reader/FEATURE.md`](docs/features/E16-v2-e11-web-responsive-reader/FEATURE.md)

---

## 🏗️ Архитектура

Astrotype — cloud‑core платформа поверх общей авторизации, профилей, оплаты и контроля доступа. Self, Career, Child и Нейротаро используют отдельные модули. Старые `reports`/`rules` сохраняются для совместимости; контролируемое отключение описано в [E20](docs/features/E20-legacy-career-retirement/FEATURE.md).

```mermaid
graph LR
    U[User] --> FE[Web / PWA / Thin clients]
    FE --> API[FastAPI API]
    API --> AUTH[Auth & Profiles]
    API --> BILLING[Billing / Subscriptions / Entitlements]
    API --> SELF[Self v2 bounded context]
    API --> CAREER[Career bounded context]
    API --> CHILD[Child bounded context]
    API --> TAROT[Tarot / daily card / journal]
    API --> REFINE[Birth-data refinement]
    SELF --> DET[Deterministic chart / facts / synthesis]
    CAREER --> CD[Career dimensions / resolver / roles]
    DET --> JOBS[Celery jobs]
    CD --> JOBS
    REFINE --> JOBS
    JOBS --> LLM[LLM Provider]
    SELF --> PG[(PostgreSQL source of truth)]
    CAREER --> PG
    CHILD --> PG
    CHILD --> JOBS
    TAROT --> PG
    TAROT --> JOBS
    BILLING --> PG
    JOBS --> REDIS[(Redis broker/runtime)]
    SCHED[Celery Beat] --> JOBS
    MON[Refinement monitor] --> JOBS
```

### Backend

- **FastAPI** + Pydantic v2
- auth/profile, billing/subscriptions and entitlement services form the platform layer
- `backend/app/modules/astrotype_v2/` is the new natal‑only bounded context
- `backend/app/modules/career/` owns questionnaire, deterministic Career artifacts, narrative, reader and PDF contracts
- **SQLAlchemy 2.0 async** + Alembic
- **PostgreSQL 16** for canonical v2 chart/fact/report artifacts
- **Redis 7** для Celery и временных служебных данных; не хранит отчёты. Счётчик главной и сбор уникальных браузеров используют отдельное от очередей хранилище.
- deterministic chart adapter over the existing low-level chart calculator
- **Celery** worker, Beat scheduler and singleton refinement-monitor queue
- report/calculation JSON persisted in PostgreSQL; PDF renders on demand from stored JSON

### Frontend

- **Next.js 16** + React 19
- **Tailwind CSS 4** + shadcn/ui‑style components
- **TanStack Query** for server state
- **Zustand** for client state
- **React Hook Form + Zod** for forms
- progressive report reader: deterministic foundation first, LLM sections inserted when ready
- responsive dashboard shell: expanded desktop sidebar, compact tablet rail and mobile drawer

### Integrations

- Existing email/password auth, verification and OAuth remain platform capabilities
- Yandex OAuth with HttpOnly cookies
- Password reset and account linking
- YooKassa payments and monthly Plus subscription lifecycle
- Birth-data geocoding/refinement with revision history and cooldown
- GitHub Actions CI/CD
- Docker Compose local environment

---

## ⚡ Быстрый старт

### Требования

- Docker + Docker Compose
- Node.js 20+ для локальной frontend‑разработки без контейнера
- Python 3.12+ для локальной backend‑разработки без контейнера

### Запуск через Docker

```bash
git clone git@github.com:fixemer90-stack/Archemap.git
cd Archemap

docker compose up -d --build
```

Сервисы:

| Сервис             | URL / назначение                                              |
| ------------------ | ------------------------------------------------------------- |
| Frontend           | http://localhost:3000                                         |
| Backend API        | http://localhost:8000                                         |
| API health         | http://localhost:8000/api/v1/health                           |
| OpenAPI            | http://localhost:8000/docs                                    |
| PostgreSQL         | `localhost:5432`, canonical application/report storage        |
| Redis              | `localhost:6379`, Celery broker/result backend                |
| Worker             | main Celery queue: Self, Career, PDF, notifications, renewals |
| Scheduler          | Celery Beat periodic jobs                                     |
| Refinement monitor | singleton `birth-data-monitor` queue                          |

### Полезные Docker-команды

```bash
docker compose ps
docker compose logs -f backend
docker compose logs -f frontend
docker compose logs -f worker scheduler refinement-monitor
docker compose up -d --build
docker compose down
```

Не удаляйте тома как обычный способ диагностики. `docker compose down -v` удаляет локальные данные; сначала проверьте настройки подключения и сделайте резервную копию всего, что нужно сохранить.

---

## 🧑‍💻 Разработка без Docker

### Backend

```bash
cd backend
uv sync --extra dev
EMAIL_PROVIDER=console uv run alembic upgrade head
EMAIL_PROVIDER=console uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

PostgreSQL и Redis должны быть доступны до запуска API/worker процессов.

### Main worker

```bash
cd backend
EMAIL_PROVIDER=console uv run celery -A workers.celery_app.app worker --loglevel=INFO -Q celery
```

### Scheduler

```bash
cd backend
EMAIL_PROVIDER=console uv run celery -A workers.celery_app.app beat --loglevel=INFO
```

### Birth-data refinement monitor

```bash
cd backend
EMAIL_PROVIDER=console uv run celery -A workers.celery_app.app worker --loglevel=INFO -Q birth-data-monitor --concurrency=1 --pool=solo
```

### Frontend

```bash
cd frontend
npm ci
npm run dev -- --hostname 0.0.0.0 --port 3000
```

---

## ✅ Проверки качества

### Backend

```bash
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest tests/unit -q
```

### Frontend

```bash
cd frontend
npx eslint .
npx prettier --check .
npx tsc --noEmit
npm test
npm run build
```

### Report UX regression

```bash
cd frontend
npm test
npm run test:e2e
```

`npm test` проверяет контракты интерфейса и приватности. `npm run test:e2e` запускает набор Playwright, не только Career; перед первым запуском установите браузер командой `npx playwright install chromium`.

---

## 📁 Структура проекта

```text
Astrotype/
├── PATCHLOG.md                    # Фактически доставленные production patches
├── backend/
│   ├── app/
│   │   ├── api/                 # Versioned API routers
│   │   ├── chart_engine/        # Ephemeris, houses, aspects, socionics
│   │   ├── core/                # Shared kernel: settings, security, base models
│   │   ├── infrastructure/      # DB, Redis, email, storage, geocoding
│   │   └── modules/             # Auth, profiles, charts, reports, narratives, billing, admin
│   ├── alembic/                 # Database migrations
│   ├── rules/                   # Rule sets for product verticals
│   │   ├── self/
│   │   └── career/
│   ├── tests/                   # Unit and integration tests
│   └── workers/                 # Celery tasks
├── frontend/
│   ├── src/
│   │   ├── app/                 # Next.js App Router
│   │   ├── components/          # UI, report, glossary, chart components
│   │   ├── hooks/               # React Query hooks
│   │   ├── lib/                 # API client, report view models, labels
│   │   └── stores/              # Zustand stores
│   └── scripts/                 # UX regression checks
├── contracts/                   # OpenAPI and AsyncAPI contracts
├── docs/
│   ├── ROADMAP-v2.md             # Self v2 core roadmap
│   ├── SRS/                      # Software Requirements Specs
│   ├── architecture/             # v2 C4, DB, cloud-core and calculation docs
│   ├── design/                   # v2 report samples/mockups
│   ├── features/                 # Self v2, platform, Career и retirement feature/story docs
│   ├── archive/                  # Historical v1 docs, reference-only
│   └── reviews/                  # Review findings and remediation docs
├── docker-compose.yml
└── README.md
```

---

## 🔐 Безопасность

- JWT хранится в HttpOnly cookies.
- OAuth callback не передаёт токены через URL.
- Refresh tokens поддерживают blacklist.
- Login и geocode endpoints защищены rate limiting.
- Production guard запрещает небезопасные default secrets.
- OAuth access tokens не хранятся в базе.
- Account linking не позволяет отвязать единственный способ входа.

---

## 📚 Документация

Бизнес-мониторинг: [E23](docs/features/E23-business-monitoring/FEATURE.md), [воронка S11](docs/features/E23-business-monitoring/S11-product-funnel.md), [контракт метрик и приватности](docs/architecture/business-monitoring-contract.md), [порядок включения и отката](docs/features/E23-business-monitoring/production-activation.md). Внешние интеграции не входят в запуск внутренней воронки.

| Документ                                                                                                                                                        | Назначение                                                           |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| [`PATCHLOG.md`](PATCHLOG.md)                                                                                                                                    | Production patches, runtime evidence и rollback anchors              |
| [`docs/ROADMAP-v2.md`](docs/ROADMAP-v2.md)                                                                                                                      | Self v2 core roadmap; production status — в Patch log и Feature docs |
| [`docs/SRS/SRS-E16-astrotype-v2-cloud-core.md`](docs/SRS/SRS-E16-astrotype-v2-cloud-core.md)                                                                    | Umbrella SRS для v2 cloud-core natal platform                        |
| [`docs/architecture/astrotype-v2-c4-architecture.md`](docs/architecture/astrotype-v2-c4-architecture.md)                                                        | C4 architecture, progressive delivery, v1 quarantine                 |
| [`docs/architecture/astrotype-v2-database-design.md`](docs/architecture/astrotype-v2-database-design.md)                                                        | v2 PostgreSQL source-of-truth schema                                 |
| [`docs/architecture/astrotype-v2-natal-report-architecture.md`](docs/architecture/astrotype-v2-natal-report-architecture.md)                                    | Natal report pipeline and section architecture                       |
| [`docs/architecture/astrotype-v2-cloud-core-mobile-desktop-strategy.md`](docs/architecture/astrotype-v2-cloud-core-mobile-desktop-strategy.md)                  | Cloud-core, Android/PWA and thin desktop strategy                    |
| [`docs/architecture/account-tier-role-foundation.md`](docs/architecture/account-tier-role-foundation.md)                                                        | Free/Plus account-tier role foundation                               |
| [`docs/architecture/account-levels-report-access-policy.md`](docs/architecture/account-levels-report-access-policy.md)                                          | Матрица уровней аккаунта и доступа к отчётам                         |
| [`docs/architecture/current-payment-confirmation-flow.md`](docs/architecture/current-payment-confirmation-flow.md)                                              | Current YooKassa payment confirmation and entitlement flow           |
| [`docs/deployment/yookassa-production-cutover.md`](docs/deployment/yookassa-production-cutover.md)                                                              | Test-to-production YooKassa cutover and rollback runbook             |
| [`docs/deployment/staging-vps.md`](docs/deployment/staging-vps.md)                                                                                              | Isolated staging runtime and YooKassa test-shop runbook              |
| [`docs/features/E6-billing-subscriptions/FEATURE.md`](docs/features/E6-billing-subscriptions/FEATURE.md)                                                        | Billing/payment feature contract and atomic stories                  |
| [`docs/features/E8-account-level-report-access/FEATURE.md`](docs/features/E8-account-level-report-access/FEATURE.md)                                            | Basic-for-all / Plus-only report access contract                     |
| [`docs/features/E10-birth-data-refinement/FEATURE.md`](docs/features/E10-birth-data-refinement/FEATURE.md)                                                      | Settings workflow for birth time/place refinement                    |
| [`docs/SRS/SRS-E10-birth-data-refinement.md`](docs/SRS/SRS-E10-birth-data-refinement.md)                                                                        | 24-hour cooldown, revision and recalculation contract                |
| [`docs/design/astrotype_career_report.md`](docs/design/astrotype_career_report.md)                                                                              | Career Report product and scoring design                             |
| [`docs/design/astrotype-career-report-sample.html`](docs/design/astrotype-career-report-sample.html)                                                            | Canonical responsive Career Report visual sample                     |
| [`docs/features/E19-career-report/FEATURE.md`](docs/features/E19-career-report/FEATURE.md)                                                                      | Career Report feature and atomic implementation Stories              |
| [`docs/SRS/SRS-E19-career-report.md`](docs/SRS/SRS-E19-career-report.md)                                                                                        | Career Report functional, data, API and quality contract             |
| [`docs/features/E20-legacy-career-retirement/FEATURE.md`](docs/features/E20-legacy-career-retirement/FEATURE.md)                                                | Planned safe retirement of legacy Career v1 paths                    |
| [`docs/design/astrotype_child_report_workflow (1).md`](docs/design/astrotype_child_report_workflow%20%281%29.md)                                                | Child Report product and workflow design                             |
| [`docs/features/E22-child-report/FEATURE.md`](docs/features/E22-child-report/FEATURE.md)                                                                        | Child Report feature and atomic implementation Stories               |
| [`docs/SRS/SRS-E22-child-report.md`](docs/SRS/SRS-E22-child-report.md)                                                                                          | Child Report functional, privacy, API and safety contract            |
| [`docs/architecture/astrotype-v2-derived-calculations/README.md`](docs/architecture/astrotype-v2-derived-calculations/README.md)                                | Derived deterministic calculation references                         |
| [`docs/architecture/astrotype-v2-balance-calculation.md`](docs/architecture/astrotype-v2-balance-calculation.md)                                                | Balance calculation rules                                            |
| [`docs/design/astrotype-v2-infographic-db-report-sample.html`](docs/design/astrotype-v2-infographic-db-report-sample.html)                                      | Canonical v2 report visual sample                                    |
| [`docs/design/astrotype-v2-infographic-db-report-data.json`](docs/design/astrotype-v2-infographic-db-report-data.json)                                          | Sample data for v2 report visual contract                            |
| [`docs/features/README.md`](docs/features/README.md)                                                                                                            | Self v2, platform, Career and retirement feature index               |
| [E26. Детский отчёт](docs/features/E26-child-report-narrative-redesign/FEATURE.md) · [Приёмка](docs/features/E26-child-report-narrative-redesign/ACCEPTANCE.md) | Версии текстов Child и результаты проверок                           |
| [E27. Нейротаро](docs/features/E27-tarot/FEATURE.md) · [SRS](docs/SRS/SRS-E27-tarot.md) · [Приёмка](docs/features/E27-tarot/S11-release.md)                     | Расклады, карта дня, дневник и выпуск                                |
| [`docs/features/E16-v2-e15-llm-runtime-integration/FEATURE.md`](docs/features/E16-v2-e15-llm-runtime-integration/FEATURE.md)                                    | Real-provider LLM runtime integration and smoke gates                |
| [`docs/features/E16-v2-e16-narrative-depth-quality/FEATURE.md`](docs/features/E16-v2-e16-narrative-depth-quality/FEATURE.md)                                    | Narrative depth quality contract and validation gates                |
| [`docs/archive/README.md`](docs/archive/README.md)                                                                                                              | Archive rules: v1 is reference-only                                  |
| [`docs/archive/v1/`](docs/archive/v1/)                                                                                                                          | Historical v1 docs retained away from active contracts               |
| [`contracts/openapi.yaml`](contracts/openapi.yaml)                                                                                                              | REST API contract, when present                                      |
| [`contracts/asyncapi.yaml`](contracts/asyncapi.yaml)                                                                                                            | Async/event contract, when present                                   |

---

## 🚢 CI/CD

GitHub Actions запускает:

- backend lint, format check, mypy;
- frontend ESLint, Prettier, TypeScript;
- backend unit/integration tests; для Нейротаро — [отдельный запуск](backend/scripts/ci-e27.sh) на изолированных PostgreSQL и Redis с проверкой миграции и запретом пропусков;
- frontend static UX regression contracts;
- Playwright Career browser smoke;
- production frontend build;
- OpenAPI / AsyncAPI validation;
- Python and npm security audit;
- backend and frontend Docker image builds after all required gates.

Workflows:

- [`.github/workflows/ci.yml`](.github/workflows/ci.yml) — lint, type checks, tests, contracts, security audit.
- [`.github/workflows/build-push-deploy.yml`](.github/workflows/build-push-deploy.yml) — публикация образов при включённой переменной `ENABLE_YCR_BUILD`; шаг выкладки на production не запускается обычным push.
- [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) — ручная заглушка, не подтверждение реальной выкладки.

---

## 📄 Лицензия

MIT — см. [`LICENSE`](LICENSE).
