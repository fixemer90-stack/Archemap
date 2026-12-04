import AxeBuilder from "@axe-core/playwright";
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "@playwright/test";
import { mockThemeMatrixApi, setStoredTheme } from "./support/mock-theme";

test.beforeEach(async ({ context, baseURL }) => {
  const origin = new URL(baseURL!).origin;
  await context.route("**/*", (route) =>
    new URL(route.request().url()).origin === origin
      ? route.continue()
      : route.abort(),
  );
});

// Model text-only resizing even for explicit px sizes. Snapshot before writing
// any styles so inherited values are not doubled twice. Keep rem-based spacing,
// device scale and viewport unchanged. Run after the fixture's UI has rendered.
async function doubleText(page: Page, samples: Locator[]) {
  const measure = () =>
    Promise.all(
      samples.map((locator) =>
        locator.evaluate((element) =>
          parseFloat(getComputedStyle(element).fontSize),
        ),
      ),
    );
  const before = await measure();
  await page.evaluate(async () => {
    await document.fonts.ready;
    const elements = [
      document.body,
      ...document.body.querySelectorAll<HTMLElement | SVGElement>("*"),
    ];
    const sizes = elements.map((element) =>
      parseFloat(getComputedStyle(element).fontSize),
    );
    elements.forEach((element, index) => {
      element.style?.setProperty(
        "font-size",
        `${2 * sizes[index]}px`,
        "important",
      );
    });
    await document.fonts.ready;
  });
  await expect.poll(measure).toEqual(before.map((size) => size * 2));
}

async function expectNoOverflow(page: Page, width: number) {
  expect(
    await page.evaluate(() => ({
      layoutWidth: document.documentElement.clientWidth,
      visualWidth: window.visualViewport?.width,
      scale: window.visualViewport?.scale,
      scrollWidth: document.documentElement.scrollWidth,
    })),
  ).toEqual({
    layoutWidth: width,
    visualWidth: width,
    scale: 1,
    scrollWidth: width,
  });
}

async function expectReadable(locator: Locator) {
  await expect(locator).toBeVisible();
  const clipped = await locator.evaluate((element) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const frame = element.getBoundingClientRect();
    const rootWidth = document.documentElement.clientWidth;
    const clipped: string[] = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim()) continue;
      range.selectNodeContents(node);
      const rects = [...range.getClientRects()];
      if (rects.length === 0) continue;
      // Font metrics can extend past a heading's line box without losing paint.
      // Check vertical containment against actual clipping ancestors and controls.
      let left = Math.max(frame.left, 0);
      let right = Math.min(frame.right, rootWidth);
      let top = element.matches("a, button") ? frame.top : -Infinity;
      let bottom = element.matches("a, button") ? frame.bottom : Infinity;
      for (
        let ancestor = node.parentElement;
        ancestor && ancestor !== document.body;
        ancestor = ancestor.parentElement
      ) {
        const style = getComputedStyle(ancestor);
        const bounds = ancestor.getBoundingClientRect();
        if (["hidden", "clip"].includes(style.overflowX)) {
          left = Math.max(left, bounds.left);
          right = Math.min(right, bounds.right);
        }
        if (["hidden", "clip"].includes(style.overflowY)) {
          top = Math.max(top, bounds.top);
          bottom = Math.min(bottom, bounds.bottom);
        }
      }
      if (
        rects.some(
          (rect) =>
            rect.left < left - 1 ||
            rect.right > right + 1 ||
            rect.top < top - 1 ||
            rect.bottom > bottom + 1,
        )
      )
        clipped.push(node.textContent);
    }
    return clipped;
  });
  expect(clipped).toEqual([]);
}

async function expectTouchTarget(locator: Locator, width: number) {
  await expect(locator).toBeVisible();
  const box = (await locator.boundingBox())!;
  expect(box.width).toBeGreaterThanOrEqual(44);
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(width);
}

async function expectKeyboardFocus(locator: Locator) {
  await expect(locator).toBeFocused();
  await expect(locator).toBeInViewport({ ratio: 1 });
  await expect
    .poll(() =>
      locator.evaluate((element) => {
        const style = getComputedStyle(element);
        return (
          element.matches(":focus-visible") &&
          ((style.outlineStyle !== "none" &&
            parseFloat(style.outlineWidth) > 0) ||
            style.boxShadow !== "none")
        );
      }),
    )
    .toBe(true);
}

for (const width of [320, 390]) {
  test(`landing keeps its CTA and heading readable at 200% text and ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    const heading = page.getByRole("heading", { level: 1 });
    await expect(heading).toHaveText(/Не гороскоп/);
    const cta = page.getByRole("link", { name: "Построить свой отчёт" });
    const privacy = page.getByText("Настройки приватности", { exact: true });
    await privacy.focus();
    await page.keyboard.press("Enter");
    const revokeConsent = page.getByRole("button", {
      name: "Отозвать согласие на аналитику",
    });
    await expect(revokeConsent).toBeEnabled();
    const process = page.getByRole("region", { name: "Как это работает" });
    const steps = process.getByRole("heading", { level: 3 });
    await expect(steps).toHaveText([
      "Введите данные рождения",
      "Мы рассчитаем карту",
      "Вы получите личный отчёт",
    ]);
    await doubleText(page, [heading, cta, steps.first()]);
    await expectNoOverflow(page, width);
    await expectReadable(heading);
    for (const step of await steps.all()) await expectReadable(step);
    for (const action of [
      cta,
      page.getByRole("link", { name: "Регистрация", exact: true }),
      page.getByRole("link", { name: "Войти", exact: true }),
    ]) {
      await expectReadable(action);
      await expectTouchTarget(action, width);
    }
    await expectReadable(
      page.getByRole("heading", { name: "Как выглядит личный портрет" }),
    );
    await expectReadable(
      page.getByRole("link", { name: "Канал автора в Telegram" }),
    );
    await expectReadable(revokeConsent);
    await expectReadable(privacy);
    await expectTouchTarget(privacy, width);
    // Chromium touch emulation is not a native device test.
    if (test.info().project.use.hasTouch) await cta.tap();
    else {
      await page
        .getByRole("link", { name: "Регистрация", exact: true })
        .focus();
      await page.keyboard.press("Tab");
      await expectKeyboardFocus(cta);
      await page.keyboard.press("Enter");
    }
    await expect(page).toHaveURL(/\/register$/);
    await expect(
      page.getByRole("heading", { name: "Создать аккаунт" }),
    ).toBeVisible();
  });

  test(`sign-in controls stay readable and keyboard reachable at 200% text and ${width}px`, async ({
    page,
  }) => {
    // Model reduced available height, not a native on-screen keyboard.
    await page.setViewportSize({ width, height: 360 });
    await page.goto("/login");
    const email = page.getByLabel("Email", { exact: true });
    const password = page.getByLabel("Пароль", { exact: true });
    const submit = page.getByRole("button", { name: "Войти", exact: true });
    const reset = page.getByRole("link", { name: "Забыли пароль?" });
    await expect(submit).toBeEnabled();
    // Wait for the auth layout's mobile input rule before sampling the base font.
    await expect(email).toHaveCSS("font-size", "16px");
    await doubleText(page, [email, password, submit, reset]);
    await expectNoOverflow(page, width);
    for (const control of [
      submit,
      page.getByRole("button", { name: "Войти через Яндекс" }),
    ]) {
      await expectReadable(control);
      await expectTouchTarget(control, width);
    }
    await email.focus();
    await page.keyboard.press("Tab");
    await expectKeyboardFocus(password);
    await page.keyboard.press("Tab");
    await expectKeyboardFocus(submit);
    await page.keyboard.press("Tab");
    await expectKeyboardFocus(reset);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/forgot-password$/);
  });

  test(`dashboard report action and drawer remain usable at 200% text and ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 560 });
    await mockThemeMatrixApi(page);
    await page.goto("/dashboard");
    const heading = page.getByRole("heading", { level: 1 });
    const action = page.getByRole("link", { name: "Открыть отчёт" });
    await expect(action).toHaveAttribute("href", "/report/v2/profile-1");
    const trigger = page.getByRole("button", { name: "Открыть меню" });
    const drawer = page.getByRole("dialog", { name: "Навигация" });
    const close = drawer.getByRole("button", { name: "Закрыть меню" });
    const settings = drawer.getByRole("link", { name: "Настройки" });
    const brand = drawer.getByRole("link", { name: "Astrotype — в кабинет" });
    const plus = drawer.getByRole("link", { name: "Аккаунт Plus активен" });
    await expectTouchTarget(trigger, width);
    await trigger.focus();
    await page.keyboard.press("Enter");
    await expect(drawer).toBeVisible();
    await expectKeyboardFocus(close);
    await doubleText(page, [heading, action, settings]);
    await expectNoOverflow(page, width);
    await expectReadable(settings);
    await expectReadable(brand);
    await expectReadable(plus);
    await expectTouchTarget(settings, width);
    await expectTouchTarget(close, width);
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expectKeyboardFocus(trigger);
    await expectNoOverflow(page, width);
    await expectReadable(heading);
    await expectReadable(action);
    await expectReadable(
      page.getByRole("link", { name: "Astrotype", exact: true }),
    );
    await expectTouchTarget(action, width);
  });
}

for (const theme of ["light", "dark"] as const) {
  test(`sign-in text and actions meet contrast at 390px in ${theme} theme`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await setStoredTheme(page, theme);
    await page.goto("/login");
    const submit = page.getByRole("button", { name: "Войти", exact: true });
    await expect(submit).toBeEnabled();
    await expect(page.locator("html")).toHaveClass(theme);
    const result = await new AxeBuilder({ page })
      .include("form")
      .withRules(["color-contrast"])
      .analyze();
    expect(result.violations).toEqual([]);
    // Confirm the primary action was measured, not left inconclusive by axe.
    const selectors = result.passes.flatMap((rule) =>
      rule.nodes.flatMap((node) =>
        node.target.filter(
          (target): target is string => typeof target === "string",
        ),
      ),
    );
    expect(
      await submit.evaluate(
        (element, selectors) =>
          selectors.some((selector) => element.matches(selector)),
        selectors,
      ),
    ).toBe(true);
  });
}
