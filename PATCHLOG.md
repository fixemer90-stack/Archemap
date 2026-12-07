# Astrotype Patch Log

Append-only журнал изменений, фактически доставленных в production. Он дополняет Git-историю и feature-документацию: фиксирует границы релиза, миграции, feature flags, backup/rollback anchor и проверенный runtime-результат.

## Правила ведения

- Новые записи добавляются сверху, сразу после этого раздела.
- Одна запись соответствует одному production rollout или hotfix.
- Указывается точный полный Git SHA, а не только название ветки.
- Запись описывает только реально применённые изменения; планы и staging-only работу сюда не добавляем.
- Для изменений схемы обязательны revision БД и проверенный backup.
- Статус `deployed` ставится только после readback production marker, health и профильных smoke-проверок.
- Документационный коммит, добавляющий запись, не меняет SHA уже развёрнутого runtime.

## 2026-12-07 · `4b0cd3e` · Child reader: убран разворот «Насколько уверенно это применять»

- **Статус:** deployed (composite; только frontend)
- **Окно:** `2026-12-07T21:38Z` → `2026-12-07T21:39Z`
- **Runtime SHA:** `4b0cd3eb32f081f024059180b8625ad9e5f15e23`
- **Предыдущий образ:** `sha256:9d1ecca45dd3ac61cddbfd61c78a763bcc55bfe34530a64eac55766350a16273` (rev `86417ce`)
- **Новый образ:** `astrotype-e26-frontend:4b0cd3eb32f0` = `sha256:5c0f9dffd583f17c3cfd7954bbe0f5c861092d619a321813a20796096edce7c1`
- **База:** без миграций
- **Feature flags:** не менялись
- **Backup:** не требовался

### Изменено

- В reader каждого раздела Child Report убран раскрывающийся блок «Насколько уверенно это применять» вместе с `confidence_note`.
- Поле `confidence_note` остаётся в ответе API и сохранённых manifest: исторические отчёты и PDF не пересобираются.

### Проверено

- CI run [47919526032](https://github.com/fixemer90-stack/Archemap/actions/runs/47919526032): completed success.
- E2E `e24-report-readers.spec.ts -g "Child: long text and disclosures"` — 7 passed (320–1440 px); раскрытие «Основания и ограничения» остаётся доступным с клавиатуры.
- В собранном образе строка «Насколько уверенно» отсутствует; `https://astrotype.ru/`, `/login`, `/api/v1/health` — 200; frontend `Ready`, revision label `4b0cd3e`.

### Rollback

- `up -d --no-deps frontend` по той же цепочке Compose без `e26-frontend.json`; прежний образ `sha256:9d1ecca4…` сохранён.

---

## 2026-12-07 · `ce7a9b3` · E26 Child narrative contract V6 на backend-сервисах

- **Статус:** deployed (composite; только backend/worker/scheduler/refinement-monitor)
- **Окно:** `2026-12-07T18:57Z` → `2026-12-07T19:02Z`
- **Runtime SHA:** `ce7a9b33c8b4670bd00c5d533797f0141a4c072f` (label `org.opencontainers.image.revision` на четырёх контейнерах)
- **Предыдущие образы:** backend `sha256:3c8390b75235840a4b146f9fb5ab0b7819d59153ed3ab4aad198afbf6fb510d8`; worker/scheduler/refinement-monitor `sha256:8df5bf227f3b0976a2516656ee3c4d6b2c257abe83963be395b74b5fdc414607`
- **Новый образ:** `astrotype-e26-backend:ce7a9b33c8b4` = `sha256:bd6b259130ffc088ca72885381eab1078f575694a3ddb36c132d8ef95d542e12`
- **База:** `e23s11a001` → `e22r050001` (применена ранее не выложенная миграция E22-R05 `child_generation_request_aliases`; собственных миграций E26 нет)
- **Feature flags:** не менялись
- **Backup:** `/root/astrotype-pre-e26-alias-20261207T205150Z.dump`, 2 905 968 Б, SHA-256 `3db1fe02dc8b5bcfb419aa8551ccdb73a0d8254cdbeb7e4d93a058e4b9c09fe5`
- **Маркеры:** `/opt/astrotype/.deploy-sha` и `.deploy-source-tree` не менялись: выложен не весь стек, frontend/postgres/redis/caddy не обновлялись.

### Добавлено

- Контракт `child_section_render_input_v6` → `child-section-prompt-v6` → `child_segment_output_v3` → `child_report_narrative_v6` для новых генераций Child Report.
- Версионированные предметные запреты разделов `child-section-boundaries-v1` и типизированные основания (`observation`, `calculation`, `age_context`, `adult_action`, `risk`, `data_state`).
- Детерминированная смысловая приёмка: объявленность утверждений, происхождение оснований, сохранение неопределённости, запреты разделов; отклонённый текст не сохраняется.

### Изменено / исправлено

- Новая генерация на `child-guidance-facts-v4` выпускает V6; исторические отчёты читаются по сохранённому `prompt_version` (V5 и старше).
- Ужесточён `medical_advice`: «дайте ребёнку лекарство» теперь распознаётся (суффикс слова).
- Исправлена регрессия выкладки: первый вариант релиза не применял ожидаемую кодом миграцию E22-R05, из-за чего `POST /api/v1/child/reports` отвечал 500 на `child_generation_request_aliases does not exist`. Миграция применена после backup; чтение replay/lineage проверено повторно.

### Проверено

- CI run [47892106108](https://github.com/fixemer90-stack/Archemap/actions/runs/47892106108) на `ce7a9b3`: completed success.
- До выкладки: полный `tests/unit/test_child` — 780 passed; целевые integration-файлы (`content_versions`, `presentation_pdf`, `citation_contract_v4`) — 9 passed на одноразовой локальной PostgreSQL 16.
- После выкладки: `backend healthy`, `/api/v1/health` → `{"status":"ok","database":"ok","redis":"ok"}`; публично `https://astrotype.ru/api/v1/health` 200, Child-эндпоинт без сессии 401, главная 200.
- В контейнерах: `CURRENT_CHILD_PROMPT_VERSION = child-section-prompt-v6`, `SECTION_BOUNDARY_VERSION = child-section-boundaries-v1`; worker `celery ready`, scheduler beat запущен.
- Новую генерацию и платный провайдер не запускали; редакционная приёмка человеком остаётся открытой.

### Rollback

- Повторить `up -d --no-deps` с теми же цепочками Compose без последнего override:
  - backend: `docker-compose.prod.yml` + `recovery.compose.json` + s05 `on.compose.json` + `next-0.json` + acquisition `capture.json` + coverage.json + retained `backend.json` + R01 `apply.json`;
  - worker/scheduler/refinement-monitor: `docker-compose.prod.yml` + `recovery-evidence/e23/a70372a/candidate.compose.json` + `next-1.json`.
- Прежние образы сохранены: backend `3c8390b7…`, остальные `8df5bf22…`.

---

## Шаблон

```markdown
## YYYY-MM-DD · `<short-sha>` · Короткое название

- **Статус:** deployed | rolled back | partial
- **Окно:** `<started UTC>` → `<verified UTC>`
- **Runtime SHA:** `<full sha>`
- **Предыдущий SHA:** `<full sha>`
- **База:** `<revision before>` → `<revision after>` или `без миграций`
- **Feature flags:** только изменённые значения
- **Backup:** путь, размер и SHA-256 или `не требовался`

### Добавлено

- ...

### Изменено / исправлено

- ...

### Проверено

- ...

### Rollback

- ...
```

---

## 2026-10-13 · `9a7ca74` · Графики расчётного слоя V2-отчёта

- **Статус:** deployed
- **Окно:** `2026-10-13T20:45:07Z` → `2026-10-13T20:55:43Z`
- **Runtime SHA:** `9a7ca747fdd5acd26aab19de9e8a5bd83324a727`
- **Предыдущий SHA:** `5da4407ee8334a784c7a1cbfa0da648595ebb0b0`
- **База:** без миграций; revision осталась `f1a2b3c4d5e6`
- **Feature flags:** без изменений
- **Backup:** rollback image `sha256:8df5c9c5966d461dceedd0da2c950db89eec6c59054dd6565b595e1e0d2ed132` (`astrotype-frontend:rollback-5da4407`) и frontend source archive SHA-256 `d686782257d2d39ffd9a98397ace060242f149b44e0eec6ebf3688bbc59225b9`

### Изменено / исправлено

- Исправлены прозрачные chart fills, единая нормализация процентов и нулевая высота пустых house bars.
- Aspect network и компактная таблица переведены на общую детерминированную выборку; добавлены legend, accessibility alternatives и progressive disclosure.
- Убрано принудительное растягивание расчётных карточек; пользовательские astro labels локализованы.

### Проверено

- Exact-SHA CI run `38458157649` и Build & Push Images run `38458157683` завершились успешно.
- Production marker прочитан как runtime SHA; scope — `release:frontend-only`.
- Новый frontend image `sha256:23355095454cb7c1263b58993a9fe0c53baa161118875c25789b6dfabaa03be8` запущен; compiled bundle содержит chart/disclosure markers.
- `health`, `/` и контрольный V2 report route вернули HTTP `200`; все Compose services работают, новых frontend errors нет.
- V2 natal chart/report counts и ID hashes до/после совпали; backend и PostgreSQL не пересоздавались.
- Временный deploy swap удалён после сборки; post-cleanup health остался green.

### Rollback

- Перетегировать `astrotype-frontend:rollback-5da4407` как `astrotype-frontend:latest`, восстановить предыдущий frontend source archive и пересоздать только service `frontend`.
- Evidence: `/opt/astrotype/backups/production/deploy-9a7ca747fdd5acd26aab19de9e8a5bd83324a727-20261013T204507Z`.

---

## 2026-10-10 · `f958e0d` · Billing, birth-data refinement и responsive navigation

- **Статус:** deployed
- **Окно:** `2026-10-10T08:13:38Z` → `2026-10-10T08:24:04Z`
- **Runtime SHA:** `f958e0d600216a5949605e65dd6c2e97fd9f5e93`
- **Предыдущий SHA:** `d87dfc8d1d2d14e04d171262f2b00a9d0f9b591a`
- **База:** `d9e0f1a2b3c4` → `f1a2b3c4d5e6`
- **Feature flags:** `BIRTH_DATA_REFINEMENT_ENABLED=true`, `NEXT_PUBLIC_BIRTH_DATA_REFINEMENT_ENABLED=true`
- **Backup:** `/opt/astrotype/backups/production/deploy-f958e0d600216a5949605e65dd6c2e97fd9f5e93-20261010T081338Z/database.dump`, `1,671,420` bytes, SHA-256 `caf83e561c755de7840e5fc843cf075bbf1c40659a4bf72a87a66a3525fe2887`

### Добавлено

- Месячная модель Plus-подписок, периоды доступа, renewal lifecycle, отмена и возобновление подписки.
- Billing UI для статуса Plus и управления подпиской.
- Production workflow уточнения времени и места рождения с отдельным monitor worker.
- Адаптивная навигация: desktop sidebar `280 → 76 px`, tablet rail и mobile drawer до `336 px`.
- Индексы мониторинга birth-data refinement и таблицы subscription-модели.

### Изменено / исправлено

- Неактивный raw payment status удалён из пользовательского billing UI.
- Незавершённая светлая тема отключена; production остаётся в проверенной тёмной теме.
- Backend Docker base закреплён на `python:3.12-slim-bookworm`, чтобы сборка не зависела от изменений плавающего `python:3.12-slim`.
- Refinement monitor изолирован в singleton queue/worker без prefork и с конфигурируемыми порогами.

### Проверено

- Production marker совпадает с runtime SHA.
- Backend, frontend, worker, scheduler, refinement-monitor, PostgreSQL и Redis запущены; health API вернул `200` и `status=ok`.
- CI для точного SHA: backend/frontend lint, tests, contracts, security audit и Docker build — success.
- Protected-table counts до и после миграции совпали; backup восстановлен в disposable database до rollout.
- Новые subscription/refinement маршруты присутствуют в live OpenAPI; unauthenticated payment и billing boundaries возвращают `401`.
- Refinement monitor выполнил задачу успешно; незарегистрированных Celery-задач и traceback нет.
- Live production UI проверен на `1440×900` и `390×844`: sidebar/drawer работают без горизонтального overflow.

### Rollback

- Исходный runtime marker: `d87dfc8d1d2d14e04d171262f2b00a9d0f9b591a`.
- Сохранены source snapshot, `.env.production` до rollout и проверенный PostgreSQL backup в каталоге evidence.
- Миграции добавляют индексы и subscription-таблицы; откат приложения без восстановления БД допустим только после проверки совместимости старого runtime со схемой `f1a2b3c4d5e6`.
