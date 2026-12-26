---
id: E29-09.06
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["S05", "S08"]
---

# 09.06 · Проверить права до чтения содержимого

[09.05](task-09-05-duplicate.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.07](task-09-07-switch.md)

**До начала:** [S05](../S05-outline.md), [S08](../S08-jobs.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Параметризовать операции из API.md, включая facts, segments, infographic, PDF и повтор. Подставить чужой ID, отсутствующую сессию и свой ID.

**Граница изменения:** [backend/app/modules/astrotype_v2/router.py](../../../../backend/app/modules/astrotype_v2/router.py). Остальные требования S09 проверяются своими карточками.

## Как подтвердить

Из корня репозитория на одноразовом PostgreSQL:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s09_access.py -k e29_09_06
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Без сессии 401, чужая и отсутствующая запись неразличимы по 404. При отказе нет загрузки защищённого тела или отправки.

Подтверждение: `6d30cf7`, 18/18. JWT, ASGI и контроль SQL при отказе. Запрос к приватному кандидату не запускает V2. [Общий прогон](../S09-publication.md#подтверждение).
