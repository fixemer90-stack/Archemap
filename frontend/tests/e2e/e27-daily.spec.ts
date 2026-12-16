import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

const path = "/products/tarot?tab=daily";
const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
const firstDay = "2026-01-10";
const nextDay = "2026-01-11";
const cutoff = Date.parse(`${nextDay}T00:00:00+03:00`);
const reading = {
  id,
  kind: "daily",
  spread: "daily",
  question: null,
  day_msk: firstDay,
  created_at: `${firstDay}T21:15:00+03:00`,
  state: "queued",
  attempt: 1,
  cards: [
    {
      id: "fool",
      name: "Шут",
      position: 1,
      label: "Карта дня",
      reversed: false,
    },
  ],
  journal: { revision: 1, note: null, favorite: false },
  body: null,
  failure: null,
};
test("saved daily art follows the canonical card and orientation before interpretation", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.route("**/api/v1/tarot/**", (route) =>
    route.fulfill({
      json: route.request().url().endsWith("/overview")
        ? overview(firstDay, id, `${nextDay}T00:00:00+03:00`)
        : {
            ...reading,
            cards: [{ ...reading.cards[0], id: "M00", reversed: true }],
          },
    }),
  );
  await page.route("**/tarot/deck-v1/M00.webp", (route) =>
    route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="100"><rect width="64" height="100" fill="navy"/></svg>',
    }),
  );
  await page.goto(`/products/tarot/readings/${id}`);
  const art = page.locator('img[src$="/tarot/deck-v1/M00.webp"]');
  await expect(art).toBeVisible();
  await expect
    .poll(() => art.evaluate((img: HTMLImageElement) => img.naturalWidth))
    .toBeGreaterThan(0);
  await expect(art).toHaveCSS("rotate", "180deg");
  await expect(page.getByText("Перевёрнутая", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Оцениваем расклад и готовим ответ."),
  ).toBeVisible();
  await page.route("**/tarot/deck-v1/M00.webp", (route) => route.abort());
  await page.reload();
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(art).toHaveCount(0);
});

function overview(day: string, daily: string | null, resets: string) {
  return {
    generation_enabled: true,
    day_msk: day,
    daily_id: daily,
    question_id: null,
    resets_at: resets,
    profile_status: "ready",
    profiles: [],
  };
}

test("daily opens only on click; a lost response reuses the same key and saved card", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.clock.setFixedTime(new Date(cutoff + 60_000));
  const writes: { key: string | undefined; body: unknown }[] = [];
  let saved = false;
  await page.route("**/api/v1/tarot/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/overview"))
      return route.fulfill({
        json: {
          ...overview(firstDay, saved ? id : null, `${nextDay}T00:00:00+03:00`),
          server_now: new Date(cutoff - 60_000).toISOString(),
        },
      });
    if (url.pathname.endsWith("/daily") && request.method() === "POST") {
      writes.push({
        key: request.headers()["idempotency-key"],
        body: request.postDataJSON(),
      });
      if (!saved) {
        saved = true;
        return route.abort("failed");
      }
      return route.fulfill({ status: 200, json: reading });
    }
    if (url.pathname.endsWith(`/readings/${id}`) && request.method() === "GET")
      return route.fulfill({ json: reading });
    throw new Error(
      `Unexpected Tarot request ${request.method()} ${url.pathname}`,
    );
  });
  await page.goto("/dashboard");
  const open = page.getByRole("button", { name: "Открыть карту дня" });
  await expect(open).toBeVisible();
  expect(writes).toHaveLength(0);
  await open.click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Связь прервалась" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Повторить запрос" }).click();
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Оцениваем расклад и готовим ответ."),
  ).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[0].key).toMatch(/^[a-f0-9-]{36}$/);
  expect(writes[0].body).toEqual({});
  expect(writes[1]).toEqual(writes[0]);
  await page.goto(path);
  await expect(
    page.getByRole("link", { name: "Посмотреть карту дня" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Посмотреть карту дня" }).click();
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
  expect(writes).toHaveLength(2);
});

test("failed daily reopens by GET despite device clock changes and a new profile", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.clock.setFixedTime(new Date(cutoff - 60_000));
  const writes: string[] = [];
  let refreshed = false;
  let reads = 0;
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    if (request.method() !== "GET") writes.push(request.method());
    if (request.url().endsWith("/overview")) {
      return route.fulfill({
        json: {
          ...overview(firstDay, id, new Date(cutoff).toISOString()),
          server_now: new Date(cutoff - 60_000).toISOString(),
          profile_status: refreshed ? "select" : "ready",
          profiles: refreshed
            ? [{ id: "profile-2", label: "Другой профиль" }]
            : [],
        },
      });
    }
    expect(request.url()).toContain(`/readings/${id}`);
    reads++;
    return route.fulfill({
      json: {
        ...reading,
        state: "failed",
        failure: {
          code: "provider_error",
          retry_after: new Date(cutoff).toISOString(),
        },
      },
    });
  });
  await page.goto(path);
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await page.clock.setFixedTime(new Date(cutoff + 86_400_000));
  refreshed = true;
  const refreshedOverview = page.waitForResponse("**/api/v1/tarot/overview");
  await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
  await refreshedOverview;
  await expect(
    page.getByRole("button", { name: "Открыть карту дня" }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: "Посмотреть карту дня" }).click();
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
  await expect(
    page.getByRole("button", { name: "Получить трактовку повторно" }),
  ).toBeVisible();
  expect(reads).toBeGreaterThanOrEqual(2);
  expect(writes).toEqual([]);
});

test("server reset refreshes the day without creating a card or changing yesterday’s URL", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.clock.install({ time: new Date(cutoff - 30_000) });
  let afterReset = false;
  const writes: string[] = [];
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    if (request.method() !== "GET") writes.push(request.method());
    const url = new URL(request.url());
    if (url.pathname.endsWith("/overview")) {
      return route.fulfill({
        json: afterReset
          ? overview(nextDay, null, "2026-01-12T00:00:00+03:00")
          : overview(firstDay, id, `${nextDay}T00:00:00+03:00`),
      });
    }
    if (url.pathname.endsWith(`/readings/${id}`))
      return route.fulfill({
        json: {
          ...reading,
          state: "ready",
          body: "Сохранённая трактовка дня.",
        },
      });
    throw new Error(`Unexpected Tarot request: ${url.pathname}`);
  });
  await page.goto(path);
  await expect(
    page.getByRole("link", { name: "Посмотреть карту дня" }),
  ).toBeVisible();
  afterReset = true;
  await page.clock.fastForward(30_500);
  await expect(
    page.getByRole("button", { name: "Открыть карту дня" }),
  ).toBeVisible();
  expect(writes).toEqual([]);
  await page.goto(`/products/tarot/readings/${id}`);
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(page.getByText(/10 января 2026 г./)).toBeVisible();
  await expect(page.getByText("Сохранённая трактовка дня.")).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
  expect(writes).toEqual([]);
});
