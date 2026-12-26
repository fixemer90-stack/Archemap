---
id: E29-09.03
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["09.02"]
---

# 09.03 · Собрать главы в порядке плана

[09.02](task-09-02-set.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.04](task-09-04-contradiction.md)

**До начала:** [09.02](task-09-02-set.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Передать полный набор в обратном порядке завершения.

**Граница изменения:** [backend/app/modules/astrotype_v2/report_assembler.py](../../../../backend/app/modules/astrotype_v2/report_assembler.py). Остальные требования S09 проверяются своими карточками.

## Как подтвердить

Из корня репозитория на одноразовом PostgreSQL:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s09.py -k e29_09_03
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Итоговый массив повторяет ключи и заголовки плана. Тела и последние абзацы совпадают с принятыми.

Подтверждение: `591f310`, 1/1. Обратный порядок завершения, короткие и длинные главы без обрезки. [Общий прогон](../S09-publication.md#подтверждение).
