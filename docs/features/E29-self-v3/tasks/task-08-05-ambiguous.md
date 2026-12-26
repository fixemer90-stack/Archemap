---
id: E29-08.05
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.04"]
---

# 08.05 · Остановить повтор при неизвестном исходе

[08.04](task-08-04-intent.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.06](task-08-06-fence.md)

**До начала:** [08.04](task-08-04-intent.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Смоделировать потерю исполнителя истечением аренды до и после фиксации намерения, затем повторить захват.

**Граница изменения:** [backend/workers/tasks/astrotype_v2.py](../../../../backend/workers/tasks/astrotype_v2.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_05
```

`test_e29_08_05_crash`: до `intent` попытка перешла в `cancelled`, новый `Jobs` получил другой токен. После `intent` попытка перешла в `unknown`, повторный `claim` вернул `None`.

## Готово, когда

- [x] Без подтверждения поставщика второй вызов заблокирован. Падение до намерения не создаёт ложной неопределённости.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
