import { expect, test, type Page } from "@playwright/test";
import { mockCareerApi } from "./support/mock-career";
import { mockE22Child } from "./support/mock-e22-child";
import { mockThemeMatrixApi, v2ReadyReport } from "./support/mock-theme";

const reportId = "a23b8a77-dc19-48cf-82a5-a9e494b9a211";
const enabled = process.env.NEXT_PUBLIC_REPORT_ENGAGEMENT_ENABLED === "true";

async function mockSelf(page: Page, status: "complete" | "partial") {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const report = structuredClone(v2ReadyReport);
  report.report.id = reportId;
  report.report.status = status;
  report.progress.report_id = reportId;
  report.progress.status = status;
  report.profile.birth_place = "PRIVATE_BIRTH_SENTINEL";
  await page.route(`**${api}`, (route) =>
    route.fulfill({
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "already_exists",
        profile_id: "profile-1",
        report_id: reportId,
        links: { report: `${api}/${reportId}` },
      },
    }),
  );
  await page.route(`**${api}/${reportId}`, (route) =>
    route.fulfill({ json: report }),
  );
}

test("Self reader sends only a bounded first-party observation when enabled", async ({
  page,
}) => {
  await mockSelf(page, "complete");
  const events: unknown[] = [];
  const origins: string[] = [];
  const referrers: (string | undefined)[] = [];
  await page.route("**/api/v1/analytics/events", async (route) => {
    const request = route.request();
    const headers = await request.allHeaders();
    origins.push(headers.origin);
    referrers.push(headers.referer);
    events.push(request.postDataJSON());
    await route.abort("failed");
  });
  await page.goto("/report/v2/profile-1?private=PRIVATE_URL_SENTINEL");
  await expect(
    page.getByRole("heading", { name: "Ваш внутренний рисунок" }),
  ).toBeVisible();
  if (enabled) {
    await expect
      .poll(() => events)
      .toEqual([
        { event: "report_opened", product: "self", report_id: reportId },
      ]);
    expect(origins).toEqual([new URL(page.url()).origin]);
    expect(referrers).toEqual([undefined]);
  }
  await page.getByText("Содержание отчёта", { exact: true }).click();
  await expect(
    page.getByRole("navigation", { name: "Разделы отчёта" }),
  ).toBeVisible();
  expect(events).toHaveLength(enabled ? 1 : 0); // Opening the TOC is not a jump.
  const link = page
    .getByRole("navigation", { name: "Разделы отчёта" })
    .getByRole("link")
    .first();
  await link.click();
  await expect(page).toHaveURL(/#self-section-/);
  if (enabled) {
    await expect.poll(() => events.length).toBe(2);
    expect(events[1]).toEqual({
      event: "report_interaction",
      product: "self",
      report_id: reportId,
      action: "toc_click",
      interaction_id: expect.stringMatching(/^[a-f0-9-]{36}$/),
    });
    await link.focus();
    await page.keyboard.press("Enter");
    await expect.poll(() => events.length).toBe(3);
    expect(events[2]).not.toEqual(events[1]);
    expect(origins).toEqual(Array(3).fill(new URL(page.url()).origin));
    expect(referrers).toEqual(Array(3).fill(undefined));
  } else {
    expect(events).toEqual([]);
  }
});

for (const product of ["career", "child"] as const) {
  for (const ready of [true, false]) {
    test(`${product}: ${ready ? "ready" : "limited"} visible reader`, async ({
      page,
    }) => {
      if (product === "career") {
        await mockCareerApi(page, {
          readerReportId: reportId,
          reportStatus: ready ? "ready" : "narrative_failed",
        });
      } else {
        await mockE22Child(page, {
          readerReportId: reportId,
          readerStatus: "ready",
          readerQuality: ready ? "ready" : "limited",
        });
      }
      await page.addInitScript(() => {
        Object.defineProperty(document, "visibilityState", {
          configurable: true,
          get: () => "hidden",
        });
      });
      const events: unknown[] = [];
      await page.route("**/api/v1/analytics/events", async (route) => {
        events.push(route.request().postDataJSON());
        await route.fulfill({ status: 503 });
      });
      await page.goto(
        product === "career"
          ? `/products/career/report/${reportId}`
          : `/reports/child/${reportId}`,
      );
      await page.getByText("Содержание отчёта", { exact: true }).click();
      const link = page
        .getByRole("navigation", { name: "Разделы отчёта" })
        .getByRole("link")
        .first();
      await link.click();
      expect(events).toEqual([]);
      await page.evaluate(() => {
        Object.defineProperty(document, "visibilityState", {
          configurable: true,
          get: () => "visible",
        });
        document.dispatchEvent(new Event("visibilitychange"));
      });
      const expectEvents = enabled && ready;
      if (expectEvents) {
        await expect
          .poll(() => events)
          .toEqual([{ event: "report_opened", product, report_id: reportId }]);
      }
      // A script-triggered click is not an explicit user interaction.
      await link.evaluate((node: HTMLElement) => node.click());
      await link.click();
      if (expectEvents) {
        await expect.poll(() => events.length).toBe(2);
        expect(events[1]).toEqual({
          event: "report_interaction",
          action: "toc_click",
          interaction_id: expect.any(String),
          product,
          report_id: reportId,
        });
      } else {
        expect(events).toEqual([]);
      }
    });
  }
}

for (const state of ["partial Self", "locked Career"] as const) {
  test(`${state}: does not observe an unreadable or incomplete report`, async ({
    page,
  }) => {
    if (state === "partial Self") {
      await mockSelf(page, "partial");
    } else {
      await mockCareerApi(page);
      await page.route(`**/api/v1/career/reports/${reportId}`, (route) =>
        route.fulfill({ status: 402, json: {} }),
      );
    }
    const events: unknown[] = [];
    await page.route("**/api/v1/analytics/events", async (route) => {
      events.push(route.request().postDataJSON());
      await route.fulfill({ status: 204 });
    });
    if (state === "partial Self") {
      await page.goto("/report/v2/profile-1");
      await expect(
        page.getByText("Часть текстовых разделов недоступна"),
      ).toBeVisible();
      await page.getByText("Содержание отчёта", { exact: true }).click();
      await page
        .getByRole("navigation", { name: "Разделы отчёта" })
        .getByRole("link")
        .first()
        .click();
      await expect(page).toHaveURL(/#self-section-/);
    } else {
      await page.goto(`/products/career/report/${reportId}`);
      await expect(
        page.getByRole("alert").filter({ hasText: "нужен активный Plus" }),
      ).toBeVisible();
      await expect(
        page.getByText("Содержание отчёта", { exact: true }),
      ).toHaveCount(0);
    }
    expect(events).toEqual([]);
  });
}
