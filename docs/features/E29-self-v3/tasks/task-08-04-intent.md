---
id: E29-08.04
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.03"]
---

# 08.04 · Зафиксировать намерение до внешнего вызова

[08.03](task-08-03-claim.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.05](task-08-05-ambiguous.md)

**До начала:** [08.03](task-08-03-claim.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

На входе тестового транспорта проверить запись через независимую сессию. Имитировать сбой фиксации.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_04
```

`test_e29_08_04_intent`: при `commit lost` список отправок пуст. При успешной фиксации независимая сессия на входе в тестовый транспорт увидела `intent_at`, отправка с действующим токеном была одна.

## Готово, когда

- [x] Запись видна до HTTP; при неуспешной фиксации отправок нет.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
