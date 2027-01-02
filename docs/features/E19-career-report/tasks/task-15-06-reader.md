---
id: E19-15.06
parent: S15
status: verified_local
kind: Разработка
depends_on: ["E19-15.05"]
---

# 15.06 · Показать авторское оглавление в кабинете

[Очередь](index.md) · [S15 / T15](../S15-career-expert-rework.md) · [E19](../FEATURE.md) · [SRS](../../../SRS/SRS-E19-career-report.md) · [15.05](task-15-05-publish.md) · [15.07](task-15-07-pdf.md)

**До начала:** [15.05](task-15-05-publish.md). **Область:** presentation.py; frontend/src/lib/career/report-view-model.ts. Короткие имена файлов относительно `backend/app/modules/career/`.

На телефоне и компьютере открыть издание с повторами заголовков, вступлением и подзаголовками. Перейти по каждой ссылке.

Проверка. Из `frontend/`: `npx playwright test tests/e2e/e19-s15-reader.spec.ts --project=chromium-desktop --project=chromium-mobile`.

- [x] У каждого пункта свой адрес. Порядок и текст совпадают с публикацией; нет пустых старых блоков или искусственных баллов.

Доказательство: база `1770453d21f76f07c3fca20e1f3ac6951c96aafd`, изолированный Next.js, подмена API. До изменения вместо авторского заголовка открывался старый шаблон. После — 10/10 Chromium desktop и mobile: 320, 820 и 1440 px, 10 блоков по порядку, 5 отдельных переходов с клавиатуры, возврат к подразделу после перезагрузки, текст без глав, повреждённое оглавление. Без записи в Career. Вместе с `e30-expert` и `career-reader-layout` — 48/48. ESLint, Prettier, TypeScript, `check-career-report-reader.mjs` и `check-career-report-parity.mjs` прошли. Для нового формата страница выбирает `CareerExpertReader` до старой модели, API уже отдаёт готовое издание. Не проверка боевого доступа.
