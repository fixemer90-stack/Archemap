import { expect, test } from "@playwright/test";
import { mockThemeMatrixApi, v2ReadyReport } from "./support/mock-theme";

const reportId = "a23b8a77-dc19-48cf-82a5-a9e494b9a211";
const enabled = process.env.NEXT_PUBLIC_REPORT_ENGAGEMENT_ENABLED === "true";

test("Self reader sends only a bounded first-party observation when enabled", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const report = structuredClone(v2ReadyReport);
  report.report.id = reportId;
  report.profile.birth_place = "PRIVATE_BIRTH_SENTINEL";
  await page.route("**/api/v1/astrotype-v2/reports/v2-report-1", (route) =>
    route.fulfill({ json: report }),
  );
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
  if (!enabled) expect(events).toEqual([]);
});
