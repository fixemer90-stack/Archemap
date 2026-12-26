---
id: E29-08.08
parent: S08
status: verified_local
kind: Интеграция
depends_on: ["08.06"]
---

# 08.08 · Запретить повтор с новым промптом

[08.07](task-08-07-budget.md) · [Очередь](index.md) · [S08](../S08-jobs.md) · [E29](../FEATURE.md) · [Приёмка](../ACCEPTANCE.md) · [08.09](task-08-09-resume.md)

**До начала:** [08.06](task-08-06-fence.md). **Тип:** Интеграция. **Требование:** FR-E29.8 / T08.

## Что проверить

Поменять только версию промпта, затем только снимок и сравнить с контрольным повтором без изменений.

**Граница изменения:** [backend/app/modules/astrotype_v2/repository.py](../../../../backend/app/modules/astrotype_v2/repository.py). Остальные требования S08 проверяются своими карточками.

## Как подтвердить

Из корня репозитория, с одноразовым PostgreSQL из фикстуры:

```sh
cd backend && E29_REQUIRE_PG=1 LLM_ENABLED=false LLM_PROVIDER=mock LLM_API_KEY='' EMAIL_PROVIDER=console .venv/bin/python -m pytest --noconftest -q tests/integration/test_e29_s08_fence.py -k e29_08_08
```

`test_e29_08_08_reuse`: реальный `Jobs.prepare` отклонил изменение `prompt` и отдельно `snapshot_id` с ошибкой `incompatible`. При точном повторе вернулись прежние политика и ключи плана, повторный захват принятого синтеза не состоялся.

## Готово, когда

- [x] Новая конфигурация не смешана со старым изданием; точный повтор читает принятый результат.

Общий локальный прогон трёх файлов S08 на `f1cc8bc`: `18 passed in 34.97s`.
