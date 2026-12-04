import { expect, test } from "@playwright/test";

const enabled = process.env.NEXT_PUBLIC_HOME_ACQUISITION_ENABLED === "true";

test("homepage acquisition requires separate consent and stops after revoke", async ({
  page,
}) => {
  const actions: string[] = [];
  await page.route("**/api/v1/analytics/acquisition", async (route) => {
    const request = route.request();
    const body = request.postDataJSON();
    expect(Object.keys(body)).toEqual(["action"]);
    expect(request.headers()["x-analytics-request"]).toBe("1");
    expect(request.headers().referer).toBeUndefined();
    actions.push(body.action);
    await route.fulfill({ status: 204 });
  });
  await page.goto("/");
  const footer = page.locator('footer[aria-label="Ссылки Astrotype"]');
  const privacy = footer.getByText("Настройки приватности", { exact: true });
  const counter = footer.getByRole("region", { name: "Подсчёт посещений" });
  await expect(privacy).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Отозвать согласие на аналитику" }),
  ).toBeHidden();
  await privacy.focus();
  await page.keyboard.press("Enter");
  await expect(
    footer.getByRole("button", { name: "Отозвать согласие на аналитику" }),
  ).toBeEnabled();
  const grant = page.getByRole("button", {
    name: "Разрешить подсчёт посещений",
  });
  if (!enabled) {
    await expect(grant).toHaveCount(0);
    expect(actions).toEqual([]);
    return;
  }
  await expect(counter.getByText("Выключен", { exact: true })).toBeVisible();
  await expect(grant).toBeVisible();
  expect(actions).toEqual([]);
  await grant.click();
  await expect.poll(() => actions).toEqual(["grant", "observe"]);
  await expect(counter.getByText("Включён", { exact: true })).toBeVisible();
  await page.reload();
  await expect.poll(() => actions).toEqual(["grant", "observe", "observe"]);
  await page.goto("/?campaign=not-collected");
  await privacy.click();
  const revoke = page.getByRole("button", {
    name: "Выключить подсчёт посещений",
    exact: true,
  });
  await expect(revoke).toBeVisible();
  await revoke.click();
  await expect(grant).toBeVisible();
  await expect(counter.getByText("Выключен", { exact: true })).toBeVisible();
  await page.goto("/");
  await privacy.click();
  await expect(grant).toBeVisible();
  expect(actions).toEqual(["grant", "observe", "observe", "revoke"]);
});
