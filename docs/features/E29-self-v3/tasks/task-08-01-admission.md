---
id: E29-08.01
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["S04", "S07"]
---

# 08.01 · Защитить повтор команды от двойного списания

[07.05](task-07-05-voice.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.02](task-08-02-dispatch.md)

**До начала:** [S04](../S04-storage.md), [S07](../S07-validation.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Отправить из двух транзакций одну команду с единым ключом. Повторить ключ с изменённым снимком.

**Граница изменения:** [backend/app/modules/astrotype_v2/repository.py](../../../../backend/app/modules/astrotype_v2/repository.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08.py -k e29_08_01
```

`test_e29_08_01_admission`: обе транзакции вернули один `edition_id`. Замена снимка или модели дала `request_conflict`. В `last_slot` из двух разных команд принята одна, вторая получила `quota_exhausted`.

## Готово, когда

- [x] Одна принятая операция и одна пользовательская квота; изменённая команда даёт конфликт.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
