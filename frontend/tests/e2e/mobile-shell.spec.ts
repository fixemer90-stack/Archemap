import type { Page } from "@playwright/test";

import { mockThemeMatrixApi } from "./support/mock-theme";
import { expect, test } from "./support/test";

async function expectNoOverflow(page: Page) {
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(await page.evaluate(() => document.documentElement.clientWidth));
}

test("mobile navigation is modal and restores focus on dismissal", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 360 });
  await mockThemeMatrixApi(page);
  await page.goto("/dashboard");
  const trigger = page.locator('button[aria-label="Открыть меню"]');
  const drawer = page.getByRole("dialog", { name: "Навигация" });
  const close = drawer.getByRole("button", { name: "Закрыть меню" });
  await expect(trigger).toBeVisible();
  await expectNoOverflow(page);

  await trigger.focus();
  await trigger.press("Enter");
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(close).toBeFocused();
  await expect(drawer.getByRole("button", { name: "Выйти" })).toBeInViewport({
    ratio: 1,
  });
  // DOM role selectors don't reflect the native dialog's implicit inertness.
  await trigger.evaluate((element) => element.focus());
  await expect(close).toBeFocused();
  await expect(page.locator("body")).toHaveCSS("overflow", "hidden");
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(trigger).toBeFocused();
  await expect(page.locator("body")).not.toHaveCSS("overflow", "hidden");

  await trigger.click();
  await page.mouse.click(310, 120);
  await expect(drawer).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await close.click();
  await expect(drawer).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await page.setViewportSize({ width: 820, height: 740 });
  await expect(drawer).toBeHidden();
  const rail = page.getByRole("complementary");
  await expect.poll(async () => (await rail.boundingBox())?.width).toBe(76);
  await expectNoOverflow(page);

  await page.setViewportSize({ width: 1440, height: 900 });
  await expect.poll(async () => (await rail.boundingBox())?.width).toBe(280);
  await rail.getByRole("button", { name: "Свернуть меню" }).click();
  await expect.poll(async () => (await rail.boundingBox())?.width).toBe(76);
  await page.setViewportSize({ width: 320, height: 360 });
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await trigger.click();
  await drawer.getByRole("link", { name: "Настройки" }).click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(drawer).toBeHidden();
});

test("auth controls stay reachable in a short 320 px viewport", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 540 });
  await mockThemeMatrixApi(page);
  await page.goto("/login");
  const password = page.getByLabel("Пароль", { exact: true });
  const submit = page.getByRole("button", { name: "Войти", exact: true });
  await password.focus();
  // Model the available height after an on-screen keyboard opens, not iOS behavior.
  await page.setViewportSize({ width: 320, height: 260 });
  await expect(password).toBeFocused();
  await expectNoOverflow(page);
  expect(
    await password.evaluate((element) =>
      parseFloat(getComputedStyle(element).fontSize),
    ),
  ).toBeGreaterThanOrEqual(16);
  expect((await submit.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  await page.keyboard.press("Tab");
  await expect(submit).toBeFocused();
  await expect(submit).toBeInViewport({ ratio: 1 });
  await page.getByRole("link", { name: "Забыли пароль?" }).click();
  await expect(
    page.getByRole("heading", { name: "Забыли пароль?" }),
  ).toBeVisible();
  await expectNoOverflow(page);
});

test("registration city suggestions support keyboard selection without covering actions", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 360 });
  const placeName = `Тестовый город ${"длинноеназвание".repeat(10)}`;
  await page.route("**/api/v1/profiles/geocode?*", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            city: "Тестовый город",
            country: "Россия",
            display_name: placeName,
            latitude: 55,
            longitude: 37,
          },
        ],
      },
    }),
  );
  await page.goto("/register");
  await page.locator("#name").fill("Тестовый Пользователь");
  await page.locator("#email").fill("responsive-fixture@example.com");
  await page.locator("#password").fill("fixture-password");
  await page.locator("#passwordConfirm").fill("fixture-password");
  const next = page.getByRole("button", { name: "Далее" });
  await next.click();
  await page.getByLabel("Дата рождения").fill("1991-04-04");
  const place = page.getByLabel("Место рождения");
  await place.fill("Тестовый");
  const suggestion = page.getByRole("button", { name: /Тестовый город/ });
  await expect(suggestion).toBeVisible();
  await place.press("Tab");
  await expect(suggestion).toBeFocused();
  await suggestion.press("Enter");
  await expect(place).toBeFocused();
  await expect(place).toHaveValue(placeName);
  await next.click();
  await expect(page.getByText(placeName, { exact: true })).toBeVisible();
  await expectNoOverflow(page);
  const submit = page.getByRole("button", { name: "Зарегистрироваться" });
  await submit.focus();
  await expect(submit).toBeInViewport({ ratio: 1 });
});
