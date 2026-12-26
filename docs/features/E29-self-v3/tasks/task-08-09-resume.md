---
id: E29-08.09
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.05", "08.07", "08.08"]
---

# 08.09 · Вызвать только недостающую главу

[08.08](task-08-08-reuse.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.10](task-08-10-parallel.md)

**До начала:** [08.05](task-08-05-ambiguous.md), [08.07](task-08-07-budget.md), [08.08](task-08-08-reuse.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

После первого прогона нет desires и action. В следующем принята action. Запустить третий, затем доставить его повторно.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_worker.py -k e29_08_09
```

`test_e29_08_09_resume`: с реальным `Jobs.prepare` и HTTP-моком `respx` после первого прохода не хватало `action` и `desires`. Второй запросил обе главы, третий — только `desires`, четвёртый не отправил запросов. После каждого прохода тест сверял сохранённые результаты с предыдущими.

## Готово, когда

- [x] В третьем прогоне единственная отправка — desires. Повтор после commit не вызывает модель, синтез и принятые главы не переписаны.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
