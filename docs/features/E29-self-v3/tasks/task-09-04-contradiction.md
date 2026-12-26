---
id: E29-09.04
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["09.03"]
---

# 09.04 · Поймать конфликт между главами

[09.03](task-09-03-order.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.05](task-09-05-duplicate.md)

**До начала:** [09.03](task-09-03-order.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Подать разные знаки одной планеты, затем разные реакции на пробу и обязательство.

**Граница изменения:** [backend/app/modules/astrotype_v2/report_assembler.py](../../../../backend/app/modules/astrotype_v2/report_assembler.py). Остальные требования S09 проверяются своими карточками.

## Как подтвердить

Из корня репозитория на одноразовом PostgreSQL:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s09.py -k e29_09_04
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Первый случай блокирует публикацию, различие психологического контекста само по себе её не блокирует.

Подтверждение: `2cce269`, 1/1. Конфликт явных знаков блокирует сборку; отрицание, другая карта и разные реакции разрешены. [Общий прогон](../S09-publication.md#подтверждение).
