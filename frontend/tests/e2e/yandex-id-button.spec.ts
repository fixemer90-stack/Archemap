import { expect, test } from "@playwright/test";
import { setStoredTheme } from "./support/mock-theme";

const oauthStart = "/api/v1/auth/oauth/yandex/start";

for (const path of ["/login", "/register"]) {
  for (const theme of ["light", "dark"] as const) {
    test(`${path} offers the branded Yandex ID entry in ${theme}`, async ({
      page,
      baseURL,
    }) => {
      await setStoredTheme(page, theme);
      if (page.viewportSize()!.width < 400)
        await page.setViewportSize({ width: 320, height: 844 });
      const target = new URL(oauthStart, baseURL).href;
      const oauthRequests: string[] = [];
      const authWrites: string[] = [];
      const providerRequests: string[] = [];
      page.on("request", (request) => {
        if (
          /(?:^|\.)(?:yandex\.(?:ru|com)|ya\.ru|yastatic\.net)$/.test(
            new URL(request.url()).hostname,
          )
        )
          providerRequests.push(request.url());
        if (
          /\/api\/v1\/auth\//.test(request.url()) &&
          request.method() === "POST"
        )
          authWrites.push(request.url());
      });
      await page.route(target, async (route) => {
        oauthRequests.push(route.request().method());
        await route.fulfill({ contentType: "text/plain", body: "OAuth start" });
      });
      await page.goto(path);
      await expect(page.locator("html")).toHaveClass(new RegExp(theme));
      const entry = page.getByRole("link", {
        name: "Войти с Яндекс ID",
        exact: true,
      });
      await expect(entry).toHaveAttribute("href", oauthStart, {
        timeout: 3500,
      });
      const artwork = entry.locator("img");
      await expect(artwork).toHaveJSProperty("naturalWidth", 228);
      await expect(artwork).toHaveJSProperty("naturalHeight", 44);
      const box = (await entry.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
      expect(oauthRequests).toEqual([]);
      expect(providerRequests).toEqual([]);
      if (path === "/login") {
        await page.keyboard.press("Tab");
        await entry.focus();
        await expect(entry).toBeFocused();
        await expect(entry).not.toHaveCSS("outline-style", "none");
        await page.keyboard.press("Enter");
      } else {
        if (await page.evaluate(() => navigator.maxTouchPoints > 0))
          await entry.tap();
        else await entry.click();
      }
      await expect(page).toHaveURL(target);
      expect(oauthRequests).toEqual(["GET"]);
      expect(authWrites).toEqual([]);
    });
  }
}

test("the first registration step is the only one with a Yandex entry", async ({
  page,
}) => {
  await page.goto("/register?step=2&email=qa%40example.com");
  await expect(
    page.getByText("Укажите данные рождения", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Войти с Яндекс ID" }),
  ).toHaveCount(0);
});
