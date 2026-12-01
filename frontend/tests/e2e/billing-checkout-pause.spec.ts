import { mockThemeMatrixApi } from "./support/mock-theme";
import { expect, test } from "./support/test";

for (const source of ["backend", "edge"] as const) {
  test(`shows localized checkout pause from ${source} without navigating or resubmitting`, async ({
    page,
  }) => {
    await mockThemeMatrixApi(page);
    await page.route("**/api/v1/billing/access", (route) =>
      route.fulfill({
        json: {
          account_tier: "free",
          access_state: "free",
          accessible_products: [],
          subscription: null,
          entitlements: [],
          latest_payment: null,
        },
      }),
    );
    const checkoutPosts: string[] = [];
    await page.route("**/api/v1/subscriptions/checkout", (route) => {
      checkoutPosts.push(route.request().method());
      return route.fulfill({
        status: 503,
        json: {
          code: "checkout_disabled",
          detail: `Diagnostic text from ${source}`,
        },
      });
    });

    await page.goto("/billing");
    const checkout = page
      .locator("#plus")
      .getByRole("button", { name: "Оформить Плюс", exact: true });
    await expect(checkout).toBeVisible();
    const pageWidth = await page.evaluate(
      () => document.documentElement.scrollWidth,
    );
    await checkout.click();
    const notice = page.locator("#plus").getByRole("alert");
    await expect(notice).toBeVisible();
    await expect(notice).toHaveText(
      "Оплата временно недоступна. Попробуйте позже.",
    );
    await expect(
      page.getByText(/Diagnostic text|checkout_disabled/),
    ).toHaveCount(0);
    await expect(checkout).toBeEnabled();
    await expect(page).toHaveURL(/\/billing$/);
    expect(checkoutPosts).toEqual(["POST"]);
    // The existing mobile shell can overflow; the new notice must not add to it.
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(pageWidth);
    expect(
      await notice.evaluate(
        (element) => element.scrollWidth <= element.clientWidth,
      ),
    ).toBe(true);
  });
}
