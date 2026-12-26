---
id: E29-08.02
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.01"]
---

# 08.02 · Восстановить доставку после сбоя очереди

[08.01](task-08-01-admission.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.03](task-08-03-claim.md)

**До начала:** [08.01](task-08-01-admission.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Остановить постановку после commit заказа, затем запустить восстановление из новой сессии.

**Граница изменения:** [backend/app/modules/astrotype_v2/repository.py](../../../../backend/app/modules/astrotype_v2/repository.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08.py -k e29_08_02
```

`test_e29_08_02_dispatch`: до commit отправок нет. После `ConnectionError` и восстановления тестовый отправитель получил тот же `edition_id`. Устаревший ACK отклонён, в БД одна запись списания квоты. Доставка проверена через callback без запуска Celery.

## Готово, когда

- [x] Принятое задание снова доступно для доставки ровно как та же операция, новая квота не расходуется.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
