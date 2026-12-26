import { mockThemeMatrixApi, v2ReadyReport } from "./support/mock-theme";
import { expect, test } from "./support/test";

const legacyOrder = [
  "growth_vector",
  "core_pattern",
  "perception_and_mind",
  "emotional_regulation",
  "agency_and_desire",
  "relationships_and_intimacy",
];
const legacy = {
  ...v2ReadyReport,
  report: {
    ...v2ReadyReport.report,
    narrative_payload: {
      section_order: legacyOrder,
      sections: legacyOrder
        .map((section_id, i) => ({
          section_id,
          title: `Глава ${i + 1}`,
          body: `Текст главы ${i + 1}.`,
        }))
        .reverse(),
    },
  },
};
const sections = [
  ["core", "Ядро вашей личности"],
  // A saved order distinct from the current registry must survive reading.
  ["perception", "Как вы воспринимаете мир и мыслите"],
  ["impression", "Каким вас видят и какой вы внутри"],
  ["emotions", "Ваши эмоции и переживания"],
  ["desires", "Чего вы на самом деле хотите"],
  ["action", "Как вы принимаете решения и действуете"],
  ["closeness", "Близость, доверие и уязвимость"],
  ["conflict", "Ваши внутренние противоречия"],
  ["blindspots", "Что вы можете не замечать в себе"],
  ["potential", "Ваши сильные стороны и нереализованный потенциал"],
].map(([key, title]) => ({
  key,
  title,
  body: `${title}. Пример из повседневной жизни.`,
}));
const current = {
  report: {
    id: legacy.report.id,
    version: 1,
    narrative_version: "self_v3",
    status: "complete",
    deterministic_payload: { facts: [], limitations: [] },
    missing_sections: [],
    narrative_payload: { sections },
  },
  progress: {
    narrative_version: "self_v3",
    generation_id: "generation-1",
    report_id: legacy.report.id,
    status: "complete",
    ready_segments: 10,
    total_segments: 10,
    failed_segments: 0,
    can_retry: false,
    error_code: null,
  },
};
for (const [name, response, titles] of [
  ["V2", legacy, legacyOrder.map((_, i) => `Глава ${i + 1}`)],
  ["V3", current, sections.map((s) => s.title)],
  [
    "unknown",
    {
      ...legacy,
      report: { ...legacy.report, narrative_version: "self_future" },
    },
    [],
  ],
] as const) {
  test(`e29_10_01: ${name}`, async ({ page }) => {
    await mockThemeMatrixApi(page);
    await page.route(
      `**/api/v1/astrotype-v2/reports/${legacy.report.id}`,
      (route) => route.fulfill({ json: response }),
    );
    await page.goto("/report/v2/profile-1");
    await expect(page.locator('[data-v2-reader="canonical"]')).toBeVisible();
    const headings = page.locator("[data-v2-section-id] h2:visible");
    await expect(headings).toHaveText([...titles]);
    if (name === "unknown") {
      await expect(
        page.getByText("Эту версию отчёта", { exact: false }),
      ).toBeVisible();
      await expect(page.getByText("Текст главы 1.")).toHaveCount(0);
    }
    if (name === "V3") {
      await expect(page.locator("[data-v2-section-id] p")).toHaveText(
        sections.map((s) => s.body),
      );
      expect(
        await page
          .locator("[data-v2-section-id]")
          .evaluateAll((nodes) =>
            nodes.map((node) => node.getAttribute("data-v2-section-id")),
          ),
      ).toEqual(sections.map((s) => s.key));
    }
  });
}
