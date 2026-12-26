---
id: E29-09.02
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["S05", "S08"]
---

# 09.02 · Обнаружить подмену отсутствующего ключа повтором

[09.01](task-09-01-partial.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.03](task-09-03-order.md)

**До начала:** [S05](../S05-outline.md), [S08](../S08-jobs.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Вместо desires подать вторую action при десяти успешных строках.

**Граница изменения:** [backend/app/modules/astrotype_v2/report_assembler.py](../../../../backend/app/modules/astrotype_v2/report_assembler.py). Остальные требования S09 проверяются своими карточками.

## Как подтвердить

Из корня репозитория на одноразовом PostgreSQL:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s09.py -k e29_09_02
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Сборка остановлена до публикации; названы лишний и пропущенный ключи, тексты не раскрыты.

Подтверждение: `e84df3a`, 2/2. Обнаружены повтор action и пропуск desires; проверены происхождение, версии и пустое тело. [Общий прогон](../S09-publication.md#подтверждение).
