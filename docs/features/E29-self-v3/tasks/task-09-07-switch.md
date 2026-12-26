---
id: E29-09.07
parent: S09
status: verified_local
kind: Интеграция
depends_on: ["09.04", "09.06", "09.05"]
---

# 09.07 · Атомарно переключить активное издание

[09.06](task-09-06-access.md) · [Очередь](index.md) · [S09](../S09-publication.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [09.08](task-09-08-progress.md)

**До начала:** [09.04](task-09-04-contradiction.md), [09.06](task-09-06-access.md), [09.05](task-09-05-duplicate.md). **Тип:** Интеграция. **Требование:** FR-E29.9 / T09.

## Что проверить

Одновременно публиковать два кандидата с одной прежней ссылкой; отдельно отозвать доступ и поменять профиль перед фиксацией.

**Граница изменения:** [публикация](../../../../backend/app/modules/astrotype_v2/self_publication.py), [репозиторий](../../../../backend/app/modules/astrotype_v2/repository.py) и [сериализация снимков](../../../../backend/alembic/versions/e29_self_snapshot_fence.py).

## Как подтвердить

Запускать весь `test_e29_s09_switch.py`, включая `test_snapshot_fence` и `test_snapshot_inverted_start`. Только одноразовый PostgreSQL через Unix-сокет из `private_pg`.

Из корня репозитория после добавления теста:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q -ra tests/integration/test_e29_s09_switch.py
```

Проверить, что именованный сценарий действительно выполнен без пропуска. Нужен результат по условию ниже, а не только код выхода.

## Готово, когда

- [x] Только допустимый победитель меняет ссылку. При устаревшем источнике или отозванном доступе старая публикация сохранена.

Подтверждение: `850a261`, `c0a8bad`, 16/16. Независимые транзакции, гонка кандидатов, откат и повторная доставка. На `e29s090001` отдельно проверен обратный порядок начала транзакций записи снимка и коррекции профиля. Устаревший источник не допускается к публикации или повтору. [T09](../S09-publication.md#подтверждение).
