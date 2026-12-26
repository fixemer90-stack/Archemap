---
id: E29-08.03
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.01", "08.02"]
---

# 08.03 · Выдать право исполнения одному worker

[08.02](task-08-02-dispatch.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.04](task-08-04-intent.md)

**До начала:** [08.01](task-08-01-admission.md), [08.02](task-08-02-dispatch.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Доставить одну задачу двум процессам с пересекающимися транзакциями.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_03
```

`test_e29_08_03_claim`: один вызов вернул сохранённый `lease_token`, второй — `None`, `intent_at` ещё пуст. В `test_e29_08_03_processes` два процесса вернули `True` и `False`. Проверено право на отправку до HTTP.

## Готово, когда

- [x] Только один получает действующее право отправить запрос, проигравший не отправляет ничего.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
