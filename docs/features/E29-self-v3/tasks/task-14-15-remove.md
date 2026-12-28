---
id: E29-14.15
parent: S14
status: verified_production
kind: Интеграция
depends_on: ["14.14"]
---

# 14.15 · Удалить только генератор Self V2

[14.14](task-14-14-observe.md) · [Очередь](index.md) · [S14](../S14-retire-self-v2.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md)

**До начала:** [14.14](task-14-14-observe.md). **Тип:** Интеграция. **Требование:** FR-E29.14 / T14.

## Что проверить

После отдельного согласования изменения кода проверить граф импортов и убрать исключительно старую авторскую ветку, её промпты и проверку генерации. Повторить T14 без этих зависимостей.

**Граница изменения:** [backend/app/modules/astrotype_v2/llm_segments.py](../../../../backend/app/modules/astrotype_v2/llm_segments.py). Правила переключения относятся только к генерации Self, не к облачному ядру Astrotype V2.

## Как подтвердить

Из корня с локальными тестовыми настройками, одноразовым PostgreSQL и перехватом HTTP:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_retirement_proof.py tests/integration/test_e29_s14*.py tests/integration/test_e29_refinement.py
```

Сохранить SHA, идентификатор теста и результат без пропусков. Подтвердить отсутствие старых вызовов перехватом транспорта, а не только состоянием интерфейса.

## Готово, когда

- [x] Нет вызываемого пути генерации Self V2. Заглушка для старых сообщений не вызывает модель. Веб, PDF, контроль доступа, расчёт карты и остальные продукты проходят регрессию. История не переписана.

## Итог после удаления · 28.12.2026

[Протокол T14](../ACCEPTANCE.md#итог-технического-выпуска) · `7473217`. Старые имена задач оставлены только для приёма запоздалых сообщений. В `backend/app`, `workers`, `scripts` нет вызывающих старый генератор функций. Архив и общие вычисления не удалены. [Перехват транспорта](../../../../backend/tests/integration/test_e29_retirement_proof.py): `test_e29_14_15_upgrade_history_and_redelivery` и `test_e29_14_15_new_or_refined`. Сводный прогон 43/43 на `c311e91`; до `7473217` изменено одно ожидание браузерного теста «Хирон», код сервера идентичен. Транспортные отказы воспроизводились только локально.

## Подготовка до удаления · 28.12.2026

По `f3f6185` проверены импорты и прямые вызовы в AST. Режим `v3_only` блокирует старую ветку, но она ещё существует. Удаление заблокировано до решения по [14.14](task-14-14-observe.md).

- Входы: `astrotype_v2/router.py` (создание и повтор), `profiles/dispatch.py` (уточнение), `workers/celery_app.py` (периодическое восстановление). Для старых сообщений `astrotype_v2.generate_natal_report` и `astrotype_v2.reconcile_interrupted_narratives` оставить обработчики без отправки и записи, убрать постановку новых задач V2.
- В `workers/tasks/astrotype_v2.py` прослежена цепочка `generate_natal_report_v2` → `_generate_natal_report_v2_async` → `_ensure_ready_segments` → `_ensure_llm_segments` → `_generate_llm_segment_safely` → `run_segment_generation_v2`. Отдельно проверить ветку `_ensure_deterministic_segments`. В `llm_segments.py` старый путь вызывает `build_segment_prompt` и `validate_segment_output_v2`.
- Не удалять модули целиком. `self_admission.py` использует `prepare_self_v3_evidence`; для V3 нужны `AcceptedSelf`, `send_self` и `check_self_prose`. Для чтения архива `api_runtime.py` и `pdf.py` импортируют `public_legacy_prose` из `segment_validation.py`. Одноимённые авторские функции Career и Child не относятся к Self.

Исходный прогон: `E29_REQUIRE_PG=1 python -m pytest --noconftest -q tests/integration/test_e29_s14*.py` в `backend` с mock и одноразовым PostgreSQL — 23/23, без пропусков. Это проверка до изменений, не приёмка 14.15. Для нового теста доставить обе старые задачи повторно, проверить ноль HTTP-отправок и неизменность архива, затем подтвердить работу перехвата контрольной отправкой V3 на mock. После удаления повторить T14.
