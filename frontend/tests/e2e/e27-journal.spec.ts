import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

const journal = "/products/tarot?tab=journal";
const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
const otherId = "a373c180-30c0-4de5-b511-86e650b4a1f2";
const record = {
  id,
  kind: "question",
  spread: "single",
  question: "Что сейчас требует внимания?",
  day_msk: "2026-01-10",
  created_at: "2026-01-09T21:15:00Z",
  cards: [
    { position: 1, label: "Ответ", id: "fool", name: "Шут", reversed: true },
  ],
  state: "ready",
};
const daily = {
  ...record,
  id: otherId,
  kind: "daily",
  spread: "daily",
  question: null,
  state: "queued",
};

test("journal navigation preserves saved cards and resolves a conflict without losing the draft", async ({
  page,
}, testInfo) => {
  if ((page.viewportSize()?.width ?? 0) < 768) {
    await page.setViewportSize({ width: 360, height: 800 });
  }
  await mockE22Child(page);
  await page.route("**/api/v1/billing/access", (route) =>
    route.fulfill({
      json: {
        account_tier: "free",
        access_state: "plus_inactive",
        accessible_products: ["self"],
        subscription: null,
        entitlements: [],
        latest_payment: null,
      },
    }),
  );
  let saved: { revision: number; note: string | null; favorite: boolean } = {
    revision: 1,
    note: "Старая заметка",
    favorite: true,
  };
  const writes: unknown[] = [];
  await page.route("**/api/v1/tarot/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/overview") && request.method() === "GET") {
      return route.fulfill({ json: { generation_enabled: false } });
    }
    if (url.pathname.endsWith("/journal") && request.method() === "GET") {
      const filter = url.searchParams.get("filter");
      const item = { ...record, favorite: saved.favorite };
      if (filter === "daily" || url.searchParams.has("cursor")) {
        return route.fulfill({
          json: { items: [{ ...daily, favorite: false }], next_cursor: null },
        });
      }
      return route.fulfill({
        json: {
          items: filter === "favorite" && !saved.favorite ? [] : [item],
          next_cursor: filter === "all" ? "page-2" : null,
        },
      });
    }
    if (
      url.pathname.endsWith(`/readings/${id}`) &&
      request.method() === "GET"
    ) {
      return route.fulfill({
        json: {
          ...record,
          attempt: 1,
          body: "Первый абзац.\n\nВторой абзац.",
          failure: null,
          journal: saved,
        },
      });
    }
    if (
      url.pathname.endsWith(`/readings/${id}/journal`) &&
      request.method() === "PATCH"
    ) {
      const patch = request.postDataJSON() as {
        revision: number;
        note?: string | null;
        favorite?: boolean;
      };
      writes.push(patch);
      if (patch.revision === 1) {
        saved = { ...saved, revision: 2, note: "Другая вкладка" };
        return route.fulfill({
          status: 409,
          json: { detail: { code: "revision_conflict" } },
        });
      }
      if (patch.revision !== saved.revision)
        throw new Error("Wrong journal revision");
      saved = { ...saved, ...patch, revision: saved.revision + 1 };
      return route.fulfill({ json: saved });
    }
    throw new Error(
      `Unexpected Tarot request: ${request.method()} ${url.pathname}`,
    );
  });
  await page.goto(journal);
  await expect(
    page.getByRole("heading", { name: "Мой дневник" }),
  ).toBeVisible();
  await expect(page.getByText("10 января 2026 г.")).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("journal.png") });
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await expect(page.getByRole("link", { name: /Карта дня/ })).toHaveCount(1);
  await page.getByRole("button", { name: "Карты дня", exact: true }).click();
  await expect(page.getByRole("link", { name: /Карта дня/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /Что сейчас/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Избранное", exact: true }).click();
  const savedReading = page.getByRole("link", {
    name: /Что сейчас требует внимания/,
  });
  await savedReading.focus();
  await savedReading.press("Enter");
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(page.getByText("Перевёрнутая", { exact: true })).toBeVisible();
  await expect(page.getByText("Первый абзац.", { exact: false })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("reading.png") });
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
  const note = page.getByRole("textbox", { name: "Личная заметка" });
  await note.fill("Новая заметка\nВторая строка");
  await page.getByRole("button", { name: "Сохранить заметку" }).click();
  await expect(page.getByText("Другая вкладка", { exact: true })).toBeVisible();
  await expect(note).toHaveValue("Новая заметка\nВторая строка");
  expect(writes).toEqual([
    { revision: 1, note: "Новая заметка\nВторая строка" },
  ]);
  await page.getByRole("button", { name: "Сохранить мою заметку" }).click();
  await expect(page.getByText("Заметка сохранена.")).toBeVisible();
  await page.getByRole("button", { name: "Убрать из избранного" }).click();
  await expect(
    page.getByRole("button", { name: "В избранное", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(note).toHaveValue("Новая заметка\nВторая строка");
  expect(writes).toEqual([
    { revision: 1, note: "Новая заметка\nВторая строка" },
    { revision: 2, note: "Новая заметка\nВторая строка" },
    { revision: 3, favorite: false },
  ]);
  expect(page.url()).not.toContain(encodeURIComponent("Новая заметка"));
  expect(
    await page.evaluate(() =>
      [localStorage, sessionStorage].some((storage) =>
        Object.values(storage).some((value) => value.includes("Новая заметка")),
      ),
    ),
  ).toBe(false);
  await expect(
    page.getByRole("button", { name: /удалить запись|удалить расклад/i }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: "В дневник" }).click();
  await page.getByRole("button", { name: "Избранное", exact: true }).click();
  await expect(page.getByText("В избранном пока ничего нет.")).toBeVisible();
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
});

test("mixed favorites refresh after PATCH and only the journal receives the note", async ({
  page,
}) => {
  await mockE22Child(page);
  const marker = "private-journal-sentinel";
  const destinations: string[] = [];
  const updates: unknown[] = [];
  const endpoint = `/api/v1/tarot/readings/${otherId}/journal`;
  let saved = { revision: 1, note: "", favorite: true };
  page.on("request", (request) => {
    if (
      request.url().includes(marker) ||
      JSON.stringify(request.headers()).includes(marker)
    )
      destinations.push("URL or header");
    if (request.postData()?.includes(marker))
      destinations.push(`${request.method()} ${request.url()}`);
  });
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === "PATCH" && url.pathname === endpoint) {
      const patch = request.postDataJSON();
      updates.push(patch);
      saved = { ...saved, ...patch, revision: saved.revision + 1 };
      return route.fulfill({ json: saved });
    }
    expect(request.method()).toBe("GET");
    if (url.pathname.endsWith("/overview"))
      return route.fulfill({ json: { generation_enabled: true } });
    if (url.pathname.endsWith(`/readings/${otherId}`))
      return route.fulfill({
        json: {
          ...daily,
          state: "ready",
          body: "Текст карты",
          attempt: 1,
          failure: null,
          journal: saved,
        },
      });
    expect(url.pathname).toBe("/api/v1/tarot/journal");
    const filter = url.searchParams.get("filter");
    const items = [
      { ...record, favorite: true },
      { ...daily, state: "ready", favorite: saved.favorite },
    ].filter(
      (item) =>
        filter === "all" ||
        filter === item.kind ||
        (filter === "favorite" && item.favorite),
    );
    return route.fulfill({ json: { items, next_cursor: null } });
  });
  await page.goto(journal);
  const choose = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  const question = page.getByRole("link", { name: /Что сейчас/ });
  const card = page.getByRole("link", { name: /Карта дня/ });
  await expect(question).toBeVisible();
  await expect(card).toBeVisible();
  await choose("Расклады");
  await expect(question).toBeVisible();
  await expect(card).toHaveCount(0);
  await choose("Избранное");
  await expect(question).toBeVisible();
  await card.click();
  const note = page.getByRole("textbox", { name: "Личная заметка" });
  await note.fill(marker);
  await choose("Сохранить заметку");
  await expect(page.getByText("Заметка сохранена.")).toBeVisible();
  await choose("Убрать из избранного");
  await expect(
    page.getByRole("button", { name: "В избранное", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "В дневник" }).click();
  await choose("Избранное");
  await expect(question).toBeVisible();
  await expect(card).toHaveCount(0);
  await choose("Карты дня");
  await expect(card).not.toContainText("В избранном");
  await card.click();
  await expect(note).toHaveValue(marker);
  await expect(page.getByText("Текст карты", { exact: true })).toBeVisible();
  expect(updates).toEqual([
    { revision: 1, note: marker },
    { revision: 2, favorite: false },
  ]);
  expect(destinations).toEqual([`PATCH ${new URL(endpoint, page.url()).href}`]);
});

test("a delayed page cannot leak results across filters", async ({ page }) => {
  await mockE22Child(page);
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  const delayed = { promise, resolve: release };
  await page.route("**/api/v1/tarot/journal?**", async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has("cursor")) {
      await delayed.promise;
      return route.fulfill({
        json: { items: [{ ...daily, favorite: false }], next_cursor: null },
      });
    }
    const all = url.searchParams.get("filter") === "all";
    return route.fulfill({
      json: {
        items: all ? [{ ...record, favorite: true }] : [],
        next_cursor: all ? "page-2" : null,
      },
    });
  });
  await page.goto(journal);
  const pending = page.waitForRequest(
    (request) => new URL(request.url()).searchParams.get("cursor") === "page-2",
  );
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await pending;
  const response = page.waitForResponse(
    (result) => new URL(result.url()).searchParams.get("cursor") === "page-2",
  );
  try {
    await page.getByRole("button", { name: "Избранное", exact: true }).click();
    await expect(page.getByText("В избранном пока ничего нет.")).toBeVisible();
  } finally {
    delayed.resolve();
  }
  await response;
  await expect(
    page.getByRole("link", { name: /Карта дня|Что сейчас/ }),
  ).toHaveCount(0);
  await expect(page.getByText("В избранном пока ничего нет.")).toBeVisible();
});

test("free account opens Tarot from the product menu without creating a reading", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.route("**/api/v1/billing/access", (route) =>
    route.fulfill({
      json: {
        account_tier: "free",
        access_state: "plus_inactive",
        accessible_products: ["self"],
        subscription: null,
        entitlements: [],
        latest_payment: null,
      },
    }),
  );
  const requests = new Set<string>();
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    requests.add(`${request.method()} ${path}`);
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          generation_enabled: false,
          day_msk: "2026-01-10",
          resets_at: "2026-01-11T00:00:00+03:00",
          profile_status: "complete",
          profiles: [],
          question_id: null,
          daily_id: null,
        },
      });
    return route.fulfill({ json: { items: [], next_cursor: null } });
  });
  await page.goto("/dashboard");
  const mobile = (page.viewportSize()?.width ?? 0) < 768;
  const openMenu = page.getByRole("button", { name: "Открыть меню" });
  const dialog = page.getByRole("dialog", { name: "Навигация" });
  if (mobile) await openMenu.click();
  const nav = (mobile ? dialog : page).getByRole("navigation", {
    name: "Продукты",
  });
  const link = nav.getByRole("link", { name: "Нейротаро", exact: true });
  await expect(link).toHaveAttribute("href", journal);
  await link.click();
  await expect(page).toHaveURL(/\/products\/tarot\?tab=journal$/);
  await expect(
    page.getByRole("heading", { name: "Мой дневник" }),
  ).toBeVisible();
  if (mobile) {
    await expect(dialog).toBeHidden();
    await openMenu.click();
  }
  await expect(link).toHaveAttribute("aria-current", "page");
  if (mobile) {
    await link.click();
    await expect(dialog).toBeHidden();
  }
  expect([...requests].sort()).toEqual([
    "GET /api/v1/tarot/journal",
    "GET /api/v1/tarot/overview",
  ]);
});

for (const status of [404, 503]) {
  test(`product menu hides Tarot after overview returns ${status}`, async ({
    page,
  }) => {
    await mockE22Child(page);
    await page.route("**/api/v1/tarot/overview", (route) =>
      route.fulfill({ status, json: { detail: { code: "unavailable" } } }),
    );
    const availability = page.waitForResponse((response) =>
      response.url().endsWith("/api/v1/tarot/overview"),
    );
    await page.goto("/dashboard");
    expect((await availability).status()).toBe(status);
    if ((page.viewportSize()?.width ?? 0) < 768)
      await page.getByRole("button", { name: "Открыть меню" }).click();
    const nav = page.getByRole("navigation", { name: "Продукты" });
    await expect(nav.getByRole("link", { name: "Self" })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Нейротаро" })).toHaveCount(0);
  });
}

test("direct journal entry displays no private data when Tarot is off", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.route("**/api/v1/tarot/**", (route) =>
    route.fulfill({ status: 404, json: { detail: { code: "not_found" } } }),
  );
  await page.goto(journal);
  await expect(
    page.getByText("Дневник недоступен.", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Мой дневник" })).toHaveCount(
    0,
  );
});
