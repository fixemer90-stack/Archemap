import type { Page } from "@playwright/test";
import { mockCareerApi } from "./support/mock-career";
import { setStoredTheme } from "./support/mock-theme";
import { expect, test } from "./support/test";
const blocks = [
  ["h1", "Работа на своих условиях"],
  ["paragraph", "Вы замечаете **детали**."],
  ["h2", "Выбор"],
  ["paragraph", "Сначала сравните задачи."],
  ["h3", "Практика"],
  ["paragraph", "Обсудите сроки."],
  ["h2", "Выбор"],
  ["paragraph", "Затем оцените нагрузку."],
  ["h3", "Практика"],
  ["paragraph", "Запишите результат."],
].map(([kind, text], i) => ({ id: i + 1, kind, text }));
const doc = {
  contract_version: "career_expert_document_v1",
  blocks,
  outline: {
    title_id: 1,
    introduction: [2],
    chapters: [3, 7].map((n) => ({
      heading_id: n,
      body: [n + 1],
      subsections: [{ heading_id: n + 2, body: [n + 3] }],
    })),
  },
};
async function open(page: Page, assembled_payload: unknown) {
  await mockCareerApi(page);
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/v1/career/") && r.method() !== "GET")
      writes.push(r.url());
  });
  await page.route("**/api/v1/career/reports/report-1", (route) =>
    route.fulfill({
      json: {
        contract_version: "career_report_read_v1",
        report_id: "report-1",
        generation_id: "generation-1",
        status: "ready",
        version: 1,
        versions: {
          scoring: "career_expert_input_v1",
          reference: "career_expert_repair_v1",
          prompt: "career_expert_author_v1",
        },
        deterministic_payload: {},
        sections: [],
        section_states: [],
        assembled_payload,
      },
    }),
  );
  await page.goto("/products/career/report/report-1");
  return writes;
}
for (const width of [1440, 820, 320])
  test(`Оглавление ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 740 });
    await setStoredTheme(page, width === 820 ? "light" : "dark");
    const writes = await open(page, doc);
    const body = page.locator("[data-expert-block]");
    await expect(page.locator("h1")).toHaveText(blocks[0].text);
    await expect(body).toHaveText(
      blocks.map((b) => (b.id === 2 ? "Вы замечаете детали." : b.text)),
    );
    await expect(body.locator("strong")).toHaveText("детали");
    await expect(
      page.getByText(/Выраженность|Краткий профиль|Карта и расчёты/),
    ).toHaveCount(0);
    await expect(
      page.getByRole("link", { name: "Скачать PDF" }),
    ).toHaveAttribute("href", "/api/v1/career/reports/report-1/pdf");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: test.info().outputPath(`book-${width}.png`),
      scale: "css",
    });
    const menu = page.getByRole("button", { name: /Содержание/ });
    const links = page
      .getByRole("navigation", { name: "Разделы отчёта" })
      .getByRole("link");
    for (const [i, n] of [2, 3, 5, 7, 9].entries()) {
      if (await menu.isVisible()) await menu.press("Enter");
      await expect(links).toHaveCount(5);
      const a = links.nth(i);
      await expect(a).toHaveText(i ? blocks[n - 1].text : "Вступление");
      const hash = `#career-block-${n}`;
      await expect(a).toHaveAttribute("href", hash);
      await a.press("Enter");
      await expect(page.locator(hash)).toBeFocused();
      await expect(page.locator(`[data-expert-block="${n}"]`)).toBeInViewport();
    }
    await page.reload();
    await expect(page.locator("#career-block-9")).toBeFocused();
    expect(writes).toEqual([]);
  });
test("Без глав и без исполнения HTML", async ({ page }) => {
  const text = '<img src="/probe"> Только абзац.';
  await open(page, {
    ...doc,
    blocks: [{ kind: "paragraph", id: 1, text }],
    outline: { title_id: null, introduction: [1], chapters: [] },
  });
  await expect(page.locator("[data-expert-block]")).toHaveText(text);
  await expect(
    page.locator("[data-expert-block] img,[data-self-toolbar]"),
  ).toHaveCount(0);
});
test("Неполное оглавление не становится старым отчётом", async ({ page }) => {
  await open(page, { ...doc, blocks: blocks.slice(0, 4) });
  await expect(page.locator("main").getByRole("alert")).toContainText(
    "Не удалось открыть отчёт",
  );
  await expect(page.locator("[data-expert-block],a[download]")).toHaveCount(0);
});
