---
id: E29-09.05
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["09.03"]
---

# 09.05 · Обнаружить дословное повторение главы

[09.04](task-09-04-contradiction.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.06](task-09-06-access.md)

**До начала:** [09.03](task-09-03-order.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Дать двум разным ключам одинаковое тело; отдельно повторить лишь один общий термин.

**Граница изменения:** [backend/app/modules/astrotype_v2/report_assembler.py](../../../../backend/app/modules/astrotype_v2/report_assembler.py). Остальные требования S09 проверяются своими карточками.

## Как подтвердить

Из корня репозитория на одноразовом PostgreSQL:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s09.py -k e29_09_05
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Дословный дубль блокирует сборку. Общий термин разрешён, смысловые повторы разбирает редактор в 12.05.

Подтверждение: `d407cac`, 1/1. Сравнение полных тел без нормализации или запрета общих слов. [Общий прогон](../S09-publication.md#подтверждение).
