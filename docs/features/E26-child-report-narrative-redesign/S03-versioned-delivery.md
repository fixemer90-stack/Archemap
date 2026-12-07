# Story E26.S03: Сохранение версий, чтение и экспорт

[Feature](FEATURE.md) · ✅ Принято на автоматических проверках · зависит от S02.

Провести новый контракт через worker, persistence, API, `presentation.py`, web reader и `pdf.py`. Сохранять выбранный снимок, версию и трассировку оснований. Не превращать экспорт в повторный расчёт или генерацию. Не добавлять новых разрешений доступа.

## Приёмка

- [x] Новая генерация создаёт новую версию; история, чтение, экспорт и совместимые повторы старых версий сохраняют правила исходного контракта. Новая генерация на `child-guidance-facts-v4` получает V6; сохранённый `prompt_version` исторического отчёта оставляет V5. E26 не добавляет собственных миграций; на проде применена ранее не выложенная миграция E22-R05 `e23s11a001 → e22r050001` (`child_generation_request_aliases`), без которой создание отчёта отвечало 500.
- [x] Через web desktop/mobile и PDF читается один сохранённый результат и тот же age snapshot, включая частичный результат и отсутствие достаточных данных. Presentation и PDF строятся из сохранённых строк; `test_narrative_v6.py` проверяет совпадение тела и снимка в HTML.
- [x] Отказ смысловой проверки не раскрывает отклонённый текст в ответах, preview, fallback, экспорте или логах. Подтверждена изоляция между детьми и между владельцами. Диагностика хранит только ограниченный код; lineage-проверки presentation/access не ослаблены.

Проверено: `backend/tests/unit/test_child/test_narrative_v6.py`, существующие `test_child_presentation_contract.py`, `test_child_citation_contract_v4.py`, `test_citation_contract_v4.py`, `test_r02_template_safety.py`.

Выложено 2026-12-07: образ `sha256:bd6b2591…` (`ce7a9b3`) на backend/worker/scheduler/refinement-monitor, health `ok`, worker `celery ready`; frontend и БД не менялись. Детали и откат — в [PATCHLOG](../../../PATCHLOG.md).
