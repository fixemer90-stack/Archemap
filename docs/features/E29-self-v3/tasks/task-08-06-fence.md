---
id: E29-08.06
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.03"]
---

# 08.06 · Отвергнуть запоздалый результат

[08.05](task-08-05-ambiguous.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.07](task-08-07-budget.md)

**До начала:** [08.03](task-08-03-claim.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Сменить право исполнения и записать результат победителя. Затем доставить прежний ответ.

**Граница изменения:** [backend/app/modules/astrotype_v2/repository.py](../../../../backend/app/modules/astrotype_v2/repository.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_06
```

`test_e29_08_06_late`: после записи победителя `finish` отверг и ответ `late` со старым токеном, и повтор победителя. В БД осталось тело победителя, запись публикации не появилась.

## Готово, когда

- [x] Старая попытка не меняет ни принятое тело, ни статус публикации.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
