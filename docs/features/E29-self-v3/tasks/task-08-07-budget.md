---
id: E29-08.07
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.04"]
---

# 08.07 · Сохранить предел повторов при перезапуске

[08.06](task-08-06-fence.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.08](task-08-08-reuse.md)

**До начала:** [08.04](task-08-04-intent.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Исчерпать лимит вызовов и повторить захват через новый экземпляр `Jobs`.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_07
```

`test_e29_08_07_budget`: при `calls=1` после `invalid_json` новый `Jobs` не получил токен, в БД сохранено `calls_exhausted`. `test_e29_08_07_intent_count` различает `calls_exhausted` и `attempts_exhausted` по истории попыток после `intent`.

## Готово, когда

- [x] Причина остановки сохранена, новый экземпляр `Jobs` не получает новый лимит.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
