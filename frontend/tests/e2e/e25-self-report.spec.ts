import type { Page } from "@playwright/test";
import {
  mockThemeMatrixApi,
  setStoredTheme,
  v2ReadyReport,
} from "./support/mock-theme";
import { expect, test } from "./support/test";

const reportPath = "/report/v2/profile-1";
const api = "**/api/v1/astrotype-v2/reports";
const generationId = "e25-generation";
const reportId = v2ReadyReport.report.id;
const title = "Ваш внутренний рисунок";
const foundation = "Карта и ключевые показатели";

async function mockProgress(page: Page, reentry = false) {
  await mockThemeMatrixApi(page);
  let status = "narrative_generating";
  let polls = 0;
  await page.route(api, (route) =>
    route.fulfill({
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: reentry ? "already_exists" : "queued",
        profile_id: "profile-1",
        ...(reentry
          ? { report_id: reportId }
          : { generation_id: generationId }),
      },
    }),
  );
  await page.route(`${api}/generations/${generationId}`, (route) => {
    polls += 1;
    return route.fulfill({
      json: {
        contract_version: "astrotype_v2_generation_status_v1",
        status,
        profile_id: "profile-1",
        generation_id: generationId,
        report_id: reportId,
        sections: [],
        diagnostics: {},
      },
    });
  });
  await page.route(`${api}/${reportId}`, (route) =>
    route.fulfill({
      json: {
        ...v2ReadyReport,
        report: {
          ...v2ReadyReport.report,
          status,
          narrative_payload: ["complete", "partial"].includes(status)
            ? v2ReadyReport.report.narrative_payload
            : null,
        },
        progress: { ...v2ReadyReport.progress, status },
      },
    }),
  );
  return {
    finish(next: string) {
      status = next;
    },
    polls: () => polls,
  };
}

test("Self replaces the loading indicator with text without reloading", async ({
  page,
}) => {
  const job = await mockProgress(page);
  await page.goto(reportPath);
  const calculation = page.getByRole("heading", { name: foundation });
  await expect(calculation).toBeVisible();
  await expect(
    page.getByText("Готовим текст отчёта. Он появится здесь автоматически"),
  ).toBeVisible();
  const icon = page.locator('[data-self-narrative-status="loading"] svg');
  await expect(icon).toHaveCSS("animation-name", "none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(icon).not.toHaveCSS("animation-name", "none");
  await expect(page.getByRole("heading", { name: title })).toHaveCount(0);
  const anchor = page.getByRole("link", { name: "В кабинет" });
  await anchor.focus();
  let loads = 0;
  page.on("load", () => {
    loads += 1;
  });
  job.finish("complete");
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await expect(icon).toHaveCount(0);
  await expect(anchor).toBeFocused();
  expect(loads).toBe(0);
  expect(job.polls()).toBeGreaterThan(1);
});

test("Self reopened mid-generation has no promise of automatic refresh", async ({
  page,
}) => {
  const job = await mockProgress(page, true);
  await page.goto(reportPath);
  await expect(
    page.getByText("Текст ещё готовится. Зайдите в отчёт чуть позже"),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: foundation })).toBeVisible();
  expect(job.polls()).toBe(0);
});

for (const theme of ["light", "dark"] as const) {
  test(`Self loading is readable on a 320px ${theme} screen`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 840 });
    await setStoredTheme(page, theme);
    await mockProgress(page);
    await page.goto(reportPath);
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${theme}\\b`),
    );
    const notice = page.locator('[data-self-narrative-status="loading"]');
    await expect(notice).toBeVisible();
    await expect(notice.locator("svg")).toHaveClass(/text-accent-gold/);
    expect(
      await notice.evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
  });
}

for (const outcome of ["narrative_failed", "partial"]) {
  test(`Self preserves available content after ${outcome}`, async ({
    page,
  }) => {
    const job = await mockProgress(page);
    await page.goto(reportPath);
    await expect(
      page.locator('[data-self-narrative-status="loading"]'),
    ).toBeVisible();
    job.finish(outcome);
    await expect(
      page.getByText(
        outcome === "partial"
          ? "Часть текстовых разделов недоступна"
          : "Не удалось подготовить текст отчёта",
      ),
    ).toBeVisible();
    await expect(
      page.locator('[data-self-narrative-status="loading"]'),
    ).toHaveCount(0);
    await expect(page.getByRole("heading", { name: foundation })).toBeVisible();
    if (outcome === "partial")
      await expect(page.getByRole("heading", { name: title })).toBeVisible();
  });
}

test("Self uses two columns on desktop and keeps its mobile width", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(reportPath);
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  const grid = page.locator("#self-calculation > div.grid").first();
  const columnsAligned = () =>
    grid.evaluate((el) => {
      const [left, right] = Array.from(el.children).map((child) =>
        child.getBoundingClientRect(),
      );
      return right.top === left.top && right.left >= left.right;
    });
  await expect.poll(columnsAligned).toBe(true);
  await expect(page.locator("[data-self-narrative-status]")).toHaveCount(0);
  const firstSection = page
    .locator('[data-v2-reader-block="narrative-section"]')
    .first();
  for (const width of [1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    const geometry = await firstSection.evaluate((section) => {
      const card = section.getBoundingClientRect();
      const paragraph = section.querySelector("p")!.getBoundingClientRect();
      const aside = section.querySelector("aside")!.getBoundingClientRect();
      return {
        prose: paragraph.width,
        gap: aside.left - paragraph.right,
        centered: Math.abs(
          paragraph.left - card.left - (card.right - aside.right),
        ),
      };
    });
    expect(geometry.prose / width).toBeGreaterThanOrEqual(0.6);
    expect(geometry.prose / width).toBeLessThanOrEqual(0.7);
    expect(geometry.gap).toBeGreaterThanOrEqual(18);
    expect(geometry.gap).toBeLessThanOrEqual(32);
    expect(geometry.centered).toBeLessThan(2);
  }
  for (const width of [1199, 1200, 1201]) {
    await page.setViewportSize({ width, height: 900 });
    await expect.poll(columnsAligned).toBe(width >= 1200);
  }
  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: 820 });
    await expect.poll(columnsAligned).toBe(false);
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBe(width);
    await expect(
      page.getByText("Содержание отчёта", { exact: true }),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: "В кабинет" })).toBeVisible();
  }
});
