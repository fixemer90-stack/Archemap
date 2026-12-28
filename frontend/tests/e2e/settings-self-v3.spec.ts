import type { Page } from "@playwright/test";
import { mockSettingsApi } from "./support/mock-settings";
import { expect, test } from "./support/test";

const revision =
  "**/api/v1/profiles/profile-1/birth-data-refinements/revision-1";
const reportId = "edition-after-refinement";
const ready = {
  revision_id: "revision-1",
  profile_id: "profile-1",
  status: "ready",
  changed_fields: ["birth_time"],
  chart_id: "chart-new",
  report_id: reportId,
  error_code: null,
  created_at: "2026-10-04T12:00:00Z",
  updated_at: "2026-10-04T12:01:00Z",
};

async function refine(page: Page) {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Уточнить данные" }).click();
  await page.getByLabel("Время", { exact: true }).fill("09:10");
  await page.getByRole("button", { name: "Проверить изменения" }).click();
  const post = page.waitForRequest(
    "**/api/v1/profiles/profile-1/birth-data-refinements",
  );
  await page
    .getByRole("button", { name: "Сохранить и обновить расчёт" })
    .click();
  const request = await post;
  expect(request.headers()["idempotency-key"]).toBeTruthy();
  expect(request.postDataJSON()).toMatchObject({
    birth_time: "09:10",
    timezone: "Europe/Moscow",
  });
  await expect(
    page.getByRole("link", { name: "Открыть текущий отчёт" }),
  ).toHaveAttribute("href", "/report/v2/profile-1");
}

test("refinement opens the newly published Self V3 through the profile reader", async ({
  page,
}) => {
  const state = await mockSettingsApi(page);
  await page.route(revision, (route) => route.fulfill({ json: ready }));
  const requests: unknown[] = [];
  await page.route("**/api/v1/astrotype-v2/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    requests.push([request.method(), path, request.postDataJSON()]);
    if (path === "/api/v1/astrotype-v2/reports")
      return route.fulfill({
        json: {
          status: "already_exists",
          profile_id: "profile-1",
          report_id: reportId,
        },
      });
    if (path !== `/api/v1/astrotype-v2/reports/${reportId}`)
      return route.abort();
    return route.fulfill({
      json: {
        active_report_id: reportId,
        report: {
          id: reportId,
          version: 2,
          narrative_version: "self_v3",
          status: "complete",
          deterministic_payload: { facts: [], limitations: [] },
          missing_sections: [],
          narrative_payload: {
            sections: [
              {
                key: "core",
                title: "Ядро вашей личности",
                body: "Текст после уточнения времени.",
              },
            ],
          },
        },
        progress: {
          narrative_version: "self_v3",
          generation_id: "new-job",
          report_id: reportId,
          status: "complete",
          ready_segments: 10,
          total_segments: 10,
          failed_segments: 0,
          can_retry: false,
          error_code: null,
        },
      },
    });
  });
  await refine(page);
  await page.getByRole("link", { name: "Открыть обновлённый отчёт" }).click();
  await expect(page).toHaveURL(/\/report\/v2\/profile-1$/);
  await expect(page.getByText("Текст после уточнения времени.")).toBeVisible();
  expect(state.refinementWrites).toBe(1);
  expect(requests).toEqual([
    [
      "POST",
      "/api/v1/astrotype-v2/reports",
      { profile_id: "profile-1", force: false },
    ],
    ["GET", `/api/v1/astrotype-v2/reports/${reportId}`, null],
  ]);
});

for (const [reason, invalid] of [
  ["missing edition", { report_id: null }],
  ["wrong profile", { profile_id: "profile-2" }],
  ["wrong revision", { revision_id: "other-revision" }],
] as const)
  test(`refinement cannot confirm a new report: ${reason}`, async ({
    page,
  }) => {
    await mockSettingsApi(page);
    await page.route(revision, (route) =>
      route.fulfill({ json: { ...ready, ...invalid } }),
    );
    await refine(page);
    await expect(
      page.getByText("Не удалось подтвердить обновление отчёта"),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Открыть текущий отчёт" }),
    ).toHaveAttribute("href", "/report/v2/profile-1");
    await expect(
      page.getByRole("link", { name: "Открыть обновлённый отчёт" }),
    ).toHaveCount(0);
  });
