---
id: E29-11.05
parent: S11
status: verified_local
kind: Интеграция
depends_on: ["11.02"]
---

# 11.05 · Отклонить неопубликованный PDF до чтения текста

[Очередь](index.md) · [S11](../S11-pdf.md) · [Матрица](../ACCEPTANCE.md) · FR-E29.11 / T11

Регрессия T11: `test_e29_09_06_candidate` для `/pdf` обнаружил чтение плана до 409 (59 прошли, 1 упал). В `router.py` проверить наличие публикации по метаданным после авторизации, не ослабляя проверку S09.

## Как подтвердить

На одноразовом PostgreSQL из фикстуры, из backend: `E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -o addopts= -q tests/integration/test_e29_s09_access.py -k 'candidate and pdf'`.

- [x] У неполного кандидата 409 и только запросы идентификаторов. Опубликованное издание доступно владельцу.

Подтверждение: [11.05](../S11-pdf.md#подтверждение). `test_e29_09_06_candidate` для PDF — 1/1, только идентификаторы до 409. `test_e29_11_02_access` — 1/1, опубликованный PDF доступен владельцу.
