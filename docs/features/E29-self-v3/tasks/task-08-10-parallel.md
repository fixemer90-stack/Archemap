---
id: E29-08.10
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.09"]
---

# 08.10 · Ограничить число одновременных запросов

[08.09](task-08-09-resume.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.01](task-09-01-partial.md)

**До начала:** [08.09](task-08-09-resume.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

На полном плане удерживать тестовые ответы до достижения установленного лимита; затем отпустить один.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_worker.py -k e29_08_10
```

`test_e29_08_10_parallel`: HTTP-мок `respx` удерживал два запроса. После освобождения одного места началась другая глава; пик остался равен двум. В PostgreSQL сохранились синтез и все главы плана.

## Готово, когда

- [x] Число активных запросов не превышает лимит. Освобождение места запускает следующую главу.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
