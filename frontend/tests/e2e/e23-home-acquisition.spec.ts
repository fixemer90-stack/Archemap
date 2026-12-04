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
  const grant = page.getByRole("button", {
    name: "Разрешить подсчёт посещений",
  });
  if (!enabled) {
    await expect(grant).toHaveCount(0);
    expect(actions).toEqual([]);
    return;
  }
  await expect(grant).toBeVisible();
  expect(actions).toEqual([]);
  await grant.click();
  await expect.poll(() => actions).toEqual(["grant", "observe"]);
  await page.reload();
  await expect.poll(() => actions).toEqual(["grant", "observe", "observe"]);
  await page.goto("/?campaign=not-collected");
  const revoke = page.getByRole("button", {
    name: "Отозвать разрешение",
    exact: true,
  });
  await expect(revoke).toBeVisible();
  await revoke.click();
  await expect(grant).toBeVisible();
  await page.goto("/");
  await expect(grant).toBeVisible();
  expect(actions).toEqual(["grant", "observe", "observe", "revoke"]);
});
