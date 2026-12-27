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

test("e29_10_02: reload before report ID resumes the same job and stops at publication", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000029";
  const report_id = "00000000-0000-4000-8000-000000000030";
  const job = `${api}/generations/${generation_id}`;
  const report = `${api}/${report_id}`;
  const requests: string[] = [];
  let reloaded = false;
  await page.route(`**${api}**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    requests.push(`${req.method()} ${path}`);
    if (path === api)
      return route.fulfill({
        status: 202,
        json: {
          contract_version: "astrotype_v2_generation_job_v1",
          status: "queued",
          profile_id: "profile-1",
          generation_id,
        },
      });
    const progress = { ...current.progress, generation_id, report_id };
    if (path === job) {
      if (!reloaded) return route.abort("connectionreset");
      return route.fulfill({
        json: {
          ...progress,
          links: { report, progress: `${report}/progress` },
        },
      });
    }
    if (path === report)
      return route.fulfill({
        json: { report: { ...current.report, id: report_id }, progress },
      });
    return route.abort();
  });
  await page.goto("/report/v2/profile-1");
  await expect.poll(() => requests).toEqual([`POST ${api}`, `GET ${job}`]);
  reloaded = true;
  await page.reload();
  await expect(page.locator("[data-v2-section-id] h2:visible")).toHaveText(
    sections.map((s) => s.title),
  );
  expect(
    await page.evaluate(() => Object.values(sessionStorage)),
  ).not.toContain(generation_id);
  // Wait beyond the five-second polling interval to catch a leftover timer.
  await page.waitForTimeout(5500);
  expect(requests).toEqual([
    `POST ${api}`,
    `GET ${job}`,
    `GET ${job}`,
    `GET ${report}`,
  ]);
});

test("e29_10_02: a removed job stops observation without a replacement order", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000031";
  const methods: string[] = [];
  await page.route(`**${api}`, (route) => {
    methods.push(route.request().method());
    return route.fulfill({
      status: 202,
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "queued",
        profile_id: "profile-1",
        generation_id,
      },
    });
  });
  await page.route(`**${api}/generations/${generation_id}`, (route) => {
    methods.push(route.request().method());
    return route.fulfill({
      status: 404,
      json: { detail: "Задание недоступно" },
    });
  });
  await page.goto("/report/v2/profile-1");
  await expect(page.getByText("Не удалось подготовить отчёт")).toBeVisible();
  expect(methods).toEqual(["POST", "GET"]);
  expect(
    await page.evaluate(() => Object.values(sessionStorage)),
  ).not.toContain(generation_id);
});

for (const anchoring of ["auto", "none"]) {
  test(`e29_10_03: calculation help stays in place with overflow-anchor ${anchoring}`, async ({
    page,
  }) => {
    await checkCalculationHelp(page, anchoring);
  });
}
async function checkCalculationHelp(
  page: import("@playwright/test").Page,
  anchoring: string,
) {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000033";
  const report_id = "00000000-0000-4000-8000-000000000034";
  const report = `${api}/${report_id}`;
  let published = false;
  const progress = () => ({
    ...current.progress,
    generation_id,
    report_id,
    ...(published
      ? {}
      : {
          status: "deterministic_ready",
          ready_segments: null,
          total_segments: null,
          failed_segments: null,
        }),
  });
  await page.route(`**${api}`, (route) =>
    route.fulfill({
      status: 202,
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "queued",
        profile_id: "profile-1",
        generation_id,
      },
    }),
  );
  await page.route(`**${api}/generations/${generation_id}`, (route) =>
    route.fulfill({
      json: {
        ...progress(),
        links: { report, progress: `${report}/progress` },
      },
    }),
  );
  await page.route(`**${report}`, (route) =>
    route.fulfill({
      json: {
        report: {
          ...current.report,
          id: report_id,
          status: progress().status,
          narrative_payload: published
            ? current.report.narrative_payload
            : null,
          deterministic_payload: {
            facts: [
              { body: "Sun", property: "sign", value: "Aries" },
              { body: "Sun", property: "sign_degree", value: 12.5 },
              { body: "Sun", property: "house", value: 4 },
              { body: "Sun", property: "retrograde", value: false },
              { body: "Moon", property: "sign", value: "Cancer" },
              {
                category: "element",
                group: "fire",
                share: 0.3,
                members: ["Sun", "Mars", "Mercury"],
                population: [
                  "Sun",
                  "Moon",
                  "Mercury",
                  "Venus",
                  "Mars",
                  "Jupiter",
                  "Saturn",
                  "Uranus",
                  "Neptune",
                  "Pluto",
                ],
                emphasis: null,
              },
              {
                participants: ["Sun", "Moon"],
                aspect: "square",
                orb: 1,
                limit: 7,
                applying: null,
              },
            ],
            limitations: [{ body: "Moon", unavailable: "house" }],
          },
        },
        progress: progress(),
      },
    }),
  );
  await page.setViewportSize({
    width: page.viewportSize()!.width,
    height: 480,
  });
  await page.goto("/report/v2/profile-1");
  await page.addStyleTag({
    content: `html,body {overflow-anchor:${anchoring};scroll-behavior:auto!important}`,
  });
  const calc = page.locator("#self-calculation");
  await expect(calc).toContainText("Овен");
  await expect(calc).toContainText("Рак");
  await expect(calc).toContainText("12,5°");
  await expect(calc).toContainText("Дом: 4");
  await expect(calc).toContainText("Ретроградность: нет");
  await expect(calc).toContainText("Огонь");
  await expect(calc).toContainText("30 %");
  await expect(calc).toContainText("Дом: недостаточно данных");
  await expect(calc).toContainText(/квадрат/i);
  await expect(calc).not.toContainText(/Moon|Sun|house|square/);
  await expect(page.locator("[data-v2-section-id]")).toHaveCount(0);
  const trigger = calc
    .getByRole("button", { name: "Пояснить термин: Знак", exact: true })
    .first();
  await trigger.evaluate((el) => el.scrollIntoView({ block: "center" }));
  await trigger.click();
  const close = page
    .getByRole("dialog")
    .getByRole("button", { name: "Закрыть" });
  await expect(close).toBeFocused();
  const top = () => trigger.evaluate((el) => el.getBoundingClientRect().top);
  const before = await top();
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  published = true;
  await expect(
    page.locator('[data-v2-reader-block="narrative"] [role="status"]'),
  ).toHaveText("Текст отчёта готов", { timeout: 15000 });
  await expect(close).toBeFocused();
  await close.click();
  await expect(
    page.getByText("Текст отчёта готов", { exact: true }),
  ).toBeInViewport();
  await expect(trigger).toBeFocused();
  await expect(trigger).toBeInViewport();
  expect(Math.abs((await top()) - before)).toBeLessThan(3);
  await expect(page.locator("[data-v2-section-id] h2")).toHaveText(
    sections.map((s) => s.title),
  );
}
