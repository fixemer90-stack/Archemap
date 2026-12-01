import { expect, test } from "@playwright/test";

import { mockThemeMatrixApi } from "./support/mock-theme";

for (const width of [390, 820, 1024]) {
  test(`billing keeps its full hero heading visible at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1180 });
    await mockThemeMatrixApi(page);
    await page.goto("/billing");
    const heading = page.getByRole("heading", { level: 1 });
    await expect(heading).toHaveText(
      "Статус аккаунта и доступ к специализированным отчётам",
    );
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    const headingFits = await heading.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const bounds = element.getBoundingClientRect();
      return [...range.getClientRects()].every(
        (rect) =>
          rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1,
      );
    });
    expect(headingFits).toBe(true);
  });
}

for (const width of [
  320, 360, 390, 430, 639, 640, 641, 768, 820, 1023, 1024, 1025, 1440,
]) {
  test(`landing aligns and keeps actions usable at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      /Не гороскоп/,
    );
    const shell = page.locator('[data-product-surface="shell"]');
    const header = shell.locator("header");
    const hero = shell.locator('[data-product-surface="hero"]');
    const footer = shell.locator("footer");
    const signup = header.getByRole("link", { name: "Регистрация" });
    const signin = header.getByRole("link", { name: "Войти" });
    const controls = [
      signup,
      signin,
      hero.getByRole("link", { name: "Построить свой отчёт" }),
    ];
    if (width < 640)
      for (const control of controls) {
        const box = await control.boundingBox();
        expect(box?.width).toBeGreaterThanOrEqual(44);
        expect(box?.height).toBeGreaterThanOrEqual(44);
      }
    const [top, body, bottom, register] = await Promise.all([
      header.boundingBox(),
      hero.boundingBox(),
      footer.boundingBox(),
      signup.boundingBox(),
    ]);
    expect(Math.abs(top!.x - body!.x)).toBeLessThanOrEqual(1);
    expect(Math.abs(top!.x - bottom!.x)).toBeLessThanOrEqual(1);
    expect(register!.x + register!.width).toBeLessThanOrEqual(
      top!.x + top!.width - 1,
    );
    const geometry = await page.evaluate(() => {
      const heading = document.querySelector("h1")!;
      const range = document.createRange();
      range.selectNodeContents(heading);
      const bounds = heading.getBoundingClientRect();
      return {
        overflow:
          document.documentElement.scrollWidth -
          document.documentElement.clientWidth,
        headingFits: [...range.getClientRects()].every(
          (r) => r.left >= bounds.left - 1 && r.right <= bounds.right + 1,
        ),
      };
    });
    expect(geometry).toEqual({ overflow: 0, headingFits: true });
    await expect(
      footer.getByRole("link", { name: "Канал автора в Telegram" }),
    ).toHaveAttribute("href", "https://t.me/bezpolisa");
  });
}
