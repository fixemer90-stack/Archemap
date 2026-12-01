import type { Locator, Page } from "@playwright/test";

import { observedOverview } from "./support/admin-business-fixtures";
import { mockCareerApi } from "./support/mock-career";
import { mockSettingsApi } from "./support/mock-settings";
import { mockThemeMatrixApi } from "./support/mock-theme";
import { expect, test } from "./support/test";

const longName = "Александра".repeat(10);
const longPlace = "Константинополь".repeat(8);
const birthDataRefinement =
  process.env.PLAYWRIGHT_E24_BIRTH_DATA_REFINEMENT ?? "on";
if (birthDataRefinement !== "on" && birthDataRefinement !== "off") {
  throw new Error("PLAYWRIGHT_E24_BIRTH_DATA_REFINEMENT must be on or off");
}

async function fitsViewport(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    await page.evaluate(() => document.documentElement.clientWidth),
  );
}

async function fitsText(locator: Locator) {
  await expect(locator).toBeVisible();
  expect(
    await locator.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const bounds = element.getBoundingClientRect();
      return Array.from(range.getClientRects()).every(
        (rect) =>
          rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1,
      );
    }),
  ).toBe(true);
}

async function touchTarget(locator: Locator) {
  await expect(locator).toBeVisible();
  const box = await locator.boundingBox();
  expect(box?.height).toBeGreaterThanOrEqual(44);
  expect(box?.width).toBeGreaterThanOrEqual(44);
}

for (const width of [320, 390]) {
  test.describe(`${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });

    test("legacy subscription URL opens the canonical billing page", async ({
      page,
    }) => {
      await mockCareerApi(page);
      await page.goto("/subscriptions");
      await expect(page).toHaveURL(/\/billing$/);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await fitsViewport(page);
    });

    test("dashboard fits saved profile text and keeps its report action reachable", async ({
      page,
    }) => {
      await mockCareerApi(page);
      await page.route("**/api/v1/users/me", (route) =>
        route.fulfill({
          json: {
            id: "user-1",
            email: "alina@example.com",
            name: longName,
            is_active: true,
          },
        }),
      );
      await page.route("**/api/v1/profiles", (route) =>
        route.fulfill({
          json: {
            items: [
              {
                id: "profile-1",
                name: longName,
                birth_date: "1990-05-17",
                birth_place: longPlace,
              },
            ],
          },
        }),
      );
      await page.goto("/dashboard");
      await fitsText(page.getByRole("heading", { level: 1 }));
      await fitsText(page.getByRole("heading", { name: longName, level: 3 }));
      const action = page.getByRole("link", { name: "Открыть отчёт" });
      await touchTarget(action);
      await expect(action).toHaveAttribute("href", "/report/v2/profile-1");
      await fitsViewport(page);
    });

    test("dashboard keeps the hero actions and Plus card in place while the profile loads", async ({
      page,
    }) => {
      await mockThemeMatrixApi(page);
      let releaseProfile!: () => void;
      const profilePending = new Promise<void>((resolve) => {
        releaseProfile = resolve;
      });
      await page.route("**/api/v1/profiles", async (route) => {
        await profilePending;
        await route.fallback();
      });
      const billingAction = page
        .locator('[data-product-surface="hero"]')
        .getByRole("link", { name: "Оплата и доступ" });
      const plus = page.getByRole("region", { name: "Статус Plus" });
      let pending: (number | undefined)[];
      try {
        await page.goto("/dashboard");
        await expect(
          page.getByRole("heading", { name: "Plus активен", exact: true }),
        ).toBeVisible();
        await expect(billingAction).toBeVisible();
        pending = [
          (await billingAction.boundingBox())?.y,
          (await plus.boundingBox())?.y,
        ];
      } finally {
        releaseProfile();
      }
      await expect(
        page.getByRole("link", { name: "Открыть отчёт" }),
      ).toHaveAttribute("href", "/report/v2/profile-1");
      expect([
        (await billingAction.boundingBox())?.y,
        (await plus.boundingBox())?.y,
      ]).toEqual(pending);
      await fitsViewport(page);
    });

    test(
      birthDataRefinement === "on"
        ? "birth-data review keeps old and new values readable without spilling"
        : "birth-data review is absent when the build flag is off",
      async ({ page }) => {
        const state = await mockSettingsApi(page);
        const edit = page.getByRole("button", { name: "Уточнить данные" });
        if (birthDataRefinement === "off") {
          await page.goto("/settings");
          await expect(page.getByLabel("Имя", { exact: true })).toHaveValue(
            "Алина",
          );
          await expect(
            page.getByRole("heading", { name: "Данные рождения" }),
          ).toHaveCount(0);
          await expect(edit).toHaveCount(0);
          await fitsViewport(page);
          expect(state.refinementWrites).toBe(0);
          return;
        }

        await page.route("**/api/v1/profiles/geocode?*", (route) =>
          route.fulfill({
            json: {
              items: [
                {
                  display_name: longPlace,
                  latitude: 52.52,
                  longitude: 13.405,
                  city: "Берлин",
                  country: "Германия",
                  timezone: "Europe/Berlin",
                  selection_token: "signed-place",
                },
              ],
            },
          }),
        );
        await page.goto("/settings");
        await expect(
          edit,
          "The E24 review fixture needs a build with NEXT_PUBLIC_BIRTH_DATA_REFINEMENT_ENABLED=true",
        ).toBeVisible();
        await edit.click();
        await page
          .getByLabel("Начните вводить город и выберите подсказку")
          .fill("Берлин");
        await page.getByRole("button", { name: longPlace }).click();
        await page.getByRole("button", { name: "Проверить изменения" }).click();
        await expect(page.getByText("Было", { exact: true })).toBeVisible();
        await expect(page.getByText("Стало", { exact: true })).toBeVisible();
        const newPlace = page.getByText(longPlace, { exact: true });
        await fitsText(newPlace);
        expect((await newPlace.boundingBox())?.width).toBeGreaterThan(
          width / 2,
        );
        const oldPlace = await page
          .getByText("Москва, Россия", { exact: true })
          .boundingBox();
        expect((await newPlace.boundingBox())?.y).toBeGreaterThanOrEqual(
          (oldPlace?.y ?? 0) + (oldPlace?.height ?? 0),
        );
        const confirm = page.getByRole("button", {
          name: "Сохранить и обновить расчёт",
        });
        await touchTarget(confirm);
        await fitsViewport(page);
        expect(state.refinementWrites).toBe(0);
      },
    );

    test("billing checkout stays reachable and a paused request does not navigate", async ({
      page,
    }) => {
      await mockCareerApi(page);
      await page.route("**/api/v1/billing/access", (route) =>
        route.fulfill({
          json: {
            account_tier: "free",
            access_state: "free",
            accessible_products: [],
            entitlements: [],
            subscription: null,
            latest_payment: null,
          },
        }),
      );
      const writes: string[] = [];
      await page.route("**/api/v1/subscriptions/checkout", (route) => {
        writes.push(route.request().method());
        return route.fulfill({
          status: 503,
          json: { code: "checkout_disabled" },
        });
      });
      await page.goto("/billing");
      const checkout = page
        .locator("#plus")
        .getByRole("button", { name: "Оформить Плюс", exact: true });
      await touchTarget(checkout);
      await checkout.click();
      await fitsText(page.locator("#plus").getByRole("alert"));
      await expect(page).toHaveURL(/\/billing$/);
      expect(writes).toEqual(["POST"]);
      await fitsViewport(page);
    });

    test("Self distinguishes loading and failure from an empty saved profile list", async ({
      page,
    }) => {
      await mockCareerApi(page);
      let release!: () => void;
      const held = new Promise<void>((resolve) => {
        release = resolve;
      });
      await page.route("**/api/v1/profiles", async (route) => {
        await held;
        await route.fulfill({
          status: 503,
          json: { detail: "internal diagnostic" },
        });
      });
      try {
        await page.goto("/products/self");
        await expect(page.getByRole("status")).toHaveText(
          "Загружаем ваши профили…",
        );
        await fitsViewport(page);
      } finally {
        release();
      }
      await expect(page.locator("main").getByRole("alert")).toHaveText(
        /Не удалось загрузить профили/,
      );
      await expect(
        page.getByRole("link", { name: "Построить карту" }),
      ).toHaveCount(0);
      await page.unroute("**/api/v1/profiles");
      await page.route("**/api/v1/profiles", (route) =>
        route.fulfill({ json: { items: [] } }),
      );
      await page.getByRole("button", { name: "Повторить" }).click();
      await touchTarget(page.getByRole("link", { name: "Построить карту" }));
      await fitsViewport(page);
    });

    test("Child opens its empty-list entry action and shows usable date fields", async ({
      page,
    }) => {
      await mockCareerApi(page);
      await page.route("**/api/v1/child/children", (route) =>
        route.fulfill({ json: { children: [] } }),
      );
      await page.goto("/products/child");
      await expect(page.getByText(/Пока нет сохранённых данных/)).toBeVisible();
      const add = page.getByRole("button", { name: "Добавить ребёнка" });
      await touchTarget(add);
      await expect(add).toHaveCSS(
        "width",
        await add
          .locator("..")
          .evaluate((element) => getComputedStyle(element).width),
      );
      await add.click();
      const date = page.getByLabel("Дата рождения");
      await touchTarget(date);
      await date.fill("2021-05-12");
      await expect(date).toHaveValue("2021-05-12");
      await fitsViewport(page);
    });

    test("Love keeps its return link touchable and exits to the dashboard", async ({
      page,
    }) => {
      await mockCareerApi(page);
      await page.goto("/products/love");
      await expect(page.getByRole("heading", { name: "Скоро" })).toBeVisible();
      const back = page.getByRole("link", { name: "Назад" });
      await touchTarget(back);
      await fitsViewport(page);
      await back.click();
      await expect(page).toHaveURL(/\/dashboard$/);
    });

    test("admin date metrics stack below their labels without clipping dates", async ({
      page,
    }) => {
      await page.route("**/api/v1/admin/business/overview", (route) =>
        route.fulfill({ json: observedOverview }),
      );
      await page.goto("/admin/business");
      const label = page.getByText("Даты регистрации", { exact: true });
      const value = label.locator("..").locator("dd");
      await fitsText(value);
      const labelBox = await label.boundingBox();
      const valueBox = await value.boundingBox();
      expect(valueBox?.y).toBeGreaterThanOrEqual(
        (labelBox?.y ?? 0) + (labelBox?.height ?? 0),
      );
      await touchTarget(page.getByRole("button", { name: "Обновить данные" }));
      await fitsViewport(page);
    });
  });
}
