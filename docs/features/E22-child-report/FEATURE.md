# E22: Astrotype Child Report

[Все фичи](../README.md) · [Карта проекта](../../../PROJECT_INDEX.md)

## Статус

🟡 В работе — BUG-50 исправлен и принят в production на `cf3a4e6` (narrative V4, immutable core version 5): **11 ready, 0 failed, 0 missing**, четыре обоснованных evidence omissions. Parent independently verified all26 source dimensions, отсутствие narrative sentence repetitions, native desktop/mobile/PDF parity и сохранность истории. S09/S10/S14 закрыты после реального provider acceptance. E22 остаётся открытым по S15–S16: quantitative/statistical budgets/window, полное independent operator-run и остальные runbook scenarios не выполнены. Предыдущие owner-исключения для budgets не являются измеренными budgets; accepted staging marker не продвинут. Active production scope явно `bug50-parent-accepted;not-e22-complete`.

## Цель

> Исправленный P1: [BUG-50 — содержательное качество Child](../../reviews/2026-10-28/BUG-50-child-content-quality.md). Реальная разрешённая V4 full generation на `cf3a4e6` принята: praise готов, все 26 dimensions и topic actions сохранены, repeated narrative sentences отсутствуют. Четыре justified omissions остаются честно обозначенными; старые reports не переписаны. Бюджет израсходован без дополнительных provider attempts. Полные S15 budgets и S16 independent operator-run остаются открытыми.

Создать вспомогательный отчёт для взрослого caregiver, который объясняет взаимодействие конкретной пары `родитель ↔ ребёнок` и предлагает возрастно-уместные действия взрослого. Отчёт не описывает ребёнка как фиксированную личность, не предсказывает его судьбу и не заменяет медицинскую, психологическую или педагогическую помощь.

Главный вопрос продукта:

> Не «какой мой ребёнок?», а «как мне лучше быть родителем именно для этого ребёнка?»

## Канонические документы

- Product/design source: [`../../design/astrotype_child_report_workflow (1).md`](../../design/astrotype_child_report_workflow%20%281%29.md)
- SRS: [`../../SRS/SRS-E22-child-report.md`](../../SRS/SRS-E22-child-report.md)
- Пользовательский и системный workflow: [`WORKFLOW.md`](./WORKFLOW.md)
- API и state machine: [`API.md`](./API.md)
- Продуктовые follow-ups и оставшиеся closure gates: [`PRODUCT-FOLLOW-UPS.md`](./PRODUCT-FOLLOW-UPS.md)
- Открытые расхождения логики по аудиту и проверяемые критерии исправлений: [план E22-R01–R17](./REMEDIATION-PLAN.md). Исторические результаты приёмки не закрывают эти пункты.
- Пакет разрешений/измерений для полного S15–S16: [`QUALIFICATION-DECISION.md`](./QUALIFICATION-DECISION.md) — разрешён staging-only native-mock прогон по предложенным пределам; результаты и независимый readback ещё ожидаются, платные calls не разрешены.

При расхождении короткой Story с продуктовым смыслом источником истины является SRS вместе с design-документом. Реализация не может ослаблять child-safety, ownership, birth-time uncertainty или immutable lineage.

## Продуктовая формула

```text
Existing Parent Natal Chart
+ Child Natal Chart with birth-time confidence
+ Parent–Child Synastry
+ Current Child Age
+ Versioned Parent Answers
→ Parent Style + Child Needs + Interaction Dimensions
→ deterministic Guidance Facts
→ bounded modular LLM narrative
→ Child Report for Parent
```

LLM не получает задачу самостоятельно рассчитывать карту, синастрию, scores, возраст или parenting conclusions. Она превращает ограниченные evidence-backed Guidance Facts в понятный narrative.

## Продуктовые принципы

1. Объект анализа — взаимодействие конкретной пары, а не «характер ребёнка».
2. Все практические рекомендации направлены на действия взрослого.
3. Детская карта не создаёт отдельный аккаунт и не даёт ребёнку auth capabilities.
4. Пол родителя или ребёнка не участвует в core scoring; caregiver role хранится отдельно.
5. Неизвестное или приблизительное время рождения обрабатывается fail-closed.
6. Core relationship report неизменяем; актуальный возрастной блок хранится отдельными snapshots.
7. Несколько детей одного владельца имеют раздельные charts, answers, generations и artifacts.
8. Narrative failure не уничтожает полезный deterministic result.
9. Web и PDF используют один persisted presentation contract и один зафиксированный age snapshot.
10. Guardrails для данных и текста о несовершеннолетнем строже, чем для обычного Natal Report.

## Продуктовый follow-up, зафиксированный владельцем

Открытый `fixemer90-stack/Archemap#51`: избыточные пороги скрывают тематические разделы при наличии исходных расчётов. Четыре omissions принятого отчёта соответствуют текущему контракту, но это не доказывает продуктовую оправданность такого ограничения. Требуется отдельное versioned исправление; сейчас оно записано к последующей работе, не реализовано. Подробности, критерии и карта оставшихся S15–S16 gates: [PRODUCT-FOLLOW-UPS.md](./PRODUCT-FOLLOW-UPS.md). BUG-50 не переоткрывается, проверенные Stories не получают новые критерии задним числом. E22 пока завершается по своим незакрытым эксплуатационным критериям; фиктивного PASS или новых paid calls нет.

Отдельная запланированная [E26 — переработка содержания](../E26-child-report-narrative-redesign/FEATURE.md) меняет правила написания новых версий отчёта, а не критерии приёмки E22 или предыдущих исправлений.

## Пользовательская ценность

Child Report помогает взрослому понять:

- как конкретному ребёнку может быть легче получать поддержку от него;
- как задавать границы без борьбы за власть;
- где естественный стиль родителя помогает контакту;
- где стиль родителя и потребности ребёнка могут расходиться;
- как объяснять новое, поддерживать самостоятельность и реагировать на сильные эмоции;
- какие конфликтные циклы вероятны и как взрослому прервать эскалацию;
- что в реакции ребёнка не следует автоматически принимать на свой счёт;
- что особенно актуально на текущем возрастном этапе.

## MVP scope

### Вход

- существующая Astrotype v2 натальная карта владельца аккаунта;
- child record: имя или псевдоним, дата рождения, место рождения, время и confidence времени;
- `relationship_type` и caregiver context;
- автоматически рассчитанный точный возраст и age stage;
- 8–12 versioned общих и age-filtered контрольных вопросов.

### Deterministic слои

- Parent Style Dimensions;
- Child Needs Dimensions как условия взаимодействия, а не personality traits;
- Parent–Child Synastry;
- Interaction Dimensions;
- Context Resolution;
- Child Guidance Facts;
- safety and confidence markers.

### Выход

1. Как пользоваться отчётом.
2. Ваш естественный стиль родителя.
3. Что помогает этому ребёнку во взаимодействии с вами.
4. Где контакт складывается естественно.
5. Возможные зоны напряжения.
6. Успокоение и поддержка.
7. Границы и правила.
8. Самостоятельность.
9. Объяснение и обучение.
10. Похвала и признание.
11. Конфликтный цикл.
12. Что не принимать на свой счёт.
13. Ваши сильные стороны в этой паре.
14. Осознанные корректировки.
15. Сейчас, в этом возрасте — отдельный versioned age snapshot.

## Вне MVP

- второй родитель и совместный доступ нескольких взрослых;
- Co-Parenting Report;
- sibling synastry и Family Dynamics;
- транзиты, Parenting Calendar и прогноз событий;
- медицинские, психиатрические, юридические или диагностические выводы;
- общий compatibility percentage;
- прогноз способностей, успеваемости, профессии или взрослой личности ребёнка;
- самостоятельный аккаунт ребёнка;
- полноценный score-driven adaptive questionnaire; MVP сохраняет extension point, но использует versioned age-filtered набор.

## Зафиксированные архитектурные решения

1. Birth-time uncertainty входит в MVP, потому что `unknown` является допустимым входом уже в первой версии.
2. `Core Relationship Report` и `Guidance for Current Age` — разные immutable artifacts.
3. Изменение birth data создаёт новую chart/report lineage и не перезаписывает историю.
4. Несколько детей поддерживаются первой версией storage/API.
5. `relationship_type` не является разрешением доступа другому человеку.
6. Канонический product identifier — существующий disabled catalog type `child`; включение возможно только после S01 и rollout gate.
7. Target access — account-level Plus policy E8; frontend не является источником права доступа.
8. Детские персональные данные имеют отдельные retention/export/delete правила до начала production rollout.

## Критерии приёмки Feature

- [x] У `unknown` birth time не используются houses, ASC, MC, house overlays и time-sensitive факты без доказанной устойчивости.
- [x] `approximate` time использует только факты, устойчивые в документированном временном окне.
- [x] Каждый Parent Style, Child Needs и Interaction score имеет confidence, evidence и version lineage.
- [x] Ни один вывод не строится из одного астрологического фактора и не маркирует ребёнка бинарным trait.
- [x] Age Resolver календарно корректен, не принимает будущую DOB/возраст `>=18` и создаёт versioned snapshots с server-derived local `as_of_date`.
- [x] Core report не мутирует при взрослении ребёнка; age update создаёт отдельную snapshot/guidance lineage.
- [x] Guidance Facts являются единственным content input LLM и не содержат unrestricted raw chart/answers.
- [x] Child-safety validators запрещают диагнозы, фатальные прогнозы, fixed labels, blame, unsafe discipline и unsupported advice.
- [x] Narrative failure сохраняет доступный `deterministic_ready` report.
- [x] Два ребёнка одного владельца не смешивают chart, answers, scores, generations, cache или artifacts.
- [x] Foreign-owner IDs не раскрывают существование child record/report; locked payload не содержит protected fields.
- [x] Create/complete/regenerate/age-update idempotent и retry-safe.
- [x] Web и PDF используют одинаковые section order, safety-filtered payload и pinned `age_snapshot_id`.
- [x] Export/delete/retention contract для данных ребёнка проверен integration tests.
- [x] Staging smoke покрывает exact/approximate/unknown time, multiple children, locked/foreign access, provider failure и PDF parity. Provider failure здесь — сохранённый native disabled-sentinel сценарий, не real upstream outage/cost test; см. S15/S16 historical evidence. Это не закрывает новый BUG-50 quality gate.

## Stories

| ID  | Story                                                                                         | Статус       |
| --- | --------------------------------------------------------------------------------------------- | ------------ |
| S01 | [Product, access, privacy и safety contract](./S01-product-access-privacy-safety-contract.md) | ✅ Завершено |
| S02 | [Storage, lineage и multiple children](./S02-storage-lineage-multiple-children.md)            | ✅ Завершено |
| S03 | [Child chart и birth-time confidence](./S03-child-chart-birth-time-confidence.md)             | ✅ Завершено |
| S04 | [Age Resolver и age snapshots](./S04-age-resolver-age-snapshots.md)                           | ✅ Завершено |
| S05 | [Parent Style engine](./S05-parent-style-engine.md)                                           | ✅ Завершено |
| S06 | [Child Needs engine](./S06-child-needs-engine.md)                                             | ✅ Завершено |
| S07 | [Synastry и Interaction engine](./S07-synastry-interaction-engine.md)                         | ✅ Завершено |
| S08 | [Questionnaire и Context Resolver](./S08-questionnaire-context-resolver.md)                   | ✅ Завершено |
| S09 | [Guidance Facts и child-safety gates](./S09-guidance-facts-safety-gates.md)                   | ✅ Завершено |
| S10 | [Modular LLM narrative](./S10-modular-llm-narrative.md)                                       | ✅ Завершено |
| S11 | [Async generation lifecycle](./S11-async-generation-lifecycle.md)                             | ✅ Завершено |
| S12 | [API, ownership и access enforcement](./S12-api-ownership-access.md)                          | ✅ Завершено |
| S13 | [Child management и questionnaire UX](./S13-child-management-questionnaire-ux.md)             | ✅ Завершено |
| S14 | [Reader, dynamic age block и PDF](./S14-reader-pdf-age-parity.md)                             | ✅ Завершено |
| S15 | [QA, observability и data safety](./S15-qa-observability-data-safety.md)                      | 🟡 В работе  |
| S16 | [Rollout runbook и live evidence](./S16-rollout-runbook-live-evidence.md)                     | 🟡 В работе  |

## Порядок реализации

```mermaid
flowchart LR
  S01[S01 contract] --> S02[S02 storage]
  S02 --> S03[S03 child chart]
  S02 --> S04[S04 age]
  S02 --> S05[S05 parent style]
  S03 --> S06[S06 child needs]
  S05 --> S07[S07 interaction]
  S06 --> S07
  S04 --> S08[S08 questionnaire/resolver]
  S07 --> S08
  S08 --> S09[S09 facts/safety]
  S09 --> S10[S10 narrative]
  S02 --> S11[S11 async lifecycle]
  S09 --> S11
  S10 --> S11
  S01 --> S12[S12 API/access]
  S11 --> S12
  S03 --> S13[S13 product UX]
  S08 --> S13
  S12 --> S13
  S10 --> S14[S14 reader/PDF]
  S12 --> S14
  S13 --> S14
  S14 --> S15[S15 QA/data safety]
  S15 --> S16[S16 rollout]
```

## Зависимости

- V2-E2 database foundation.
- V2-E3 natal chart adapter.
- V2-E5 facts/evidence.
- V2-E6 synthesis/outline ownership patterns.
- V2-E7/V2-E15 modular real-provider LLM runtime.
- V2-E10 async API/status lifecycle.
- V2-E11 responsive report reader.
- E6 billing lifecycle и E8 account-level report access.
- E10 birth-data refinement patterns для versioned corrections.

## Документационная готовность

Feature, SRS, workflow, API и атомарные Stories подготовлены. S01–S08 закрыты исполняемыми product/privacy, storage, chart-confidence, age, Parent Style, Child Needs, pair Interaction и questionnaire/context контрактами. S07 использует underlying raw lineage ownership вместо derived score IDs, canonicalizes overlapping fit families, сохраняет contradictory Saturn leaves при bounded cancellation, покрывает полный normative directional pair catalog и exact/exact angle contacts, проверяет cyclic cusp geometry, fail-closed отклоняет malformed chart inputs, а create/reload заново валидирует persisted evidence и fit leaves против свежих pinned charts/timing и exact upstream score rows. S08 добавляет backend-owned десятивопросный age-filtered catalog, isolated editable drafts, server-owned canonical completion hash, completed-session/answer immutability и deterministic seven-output Context Resolver. Resolver сохраняет confirmation/contradiction/ambiguity как versioned safe codes с score/answer/age lineage, не меняет Interaction scores и не переносит raw answer values в downstream contract. PostgreSQL regression покрывает concurrent draft creation, idempotent completion, raw trigger guards и real `e6→f7→e6→f7` migration.
