import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

test("profile confirmation is explicit and returns to the question without creating a reading", async ({
  page,
}) => {
  await mockE22Child(page);
  const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
  const writes: unknown[] = [];
  let confirmed = false;
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          generation_enabled: true,
          profile_status: confirmed ? "ready" : "confirm",
          profiles: [{ id, label: "Мой профиль" }],
          question_id: null,
          daily_id: null,
          day_msk: "2026-01-10",
          resets_at: "2026-01-11T00:00:00+03:00",
        },
      });
    expect(path).toBe("/api/v1/tarot/context/confirm");
    expect(request.method()).toBe("POST");
    writes.push(request.postDataJSON());
    confirmed = true;
    return route.fulfill({ json: { profile_id: id, status: "ready" } });
  });
  await page.goto("/products/tarot");
  await page.getByRole("link", { name: "Проверить данные профиля" }).click();
  await expect(page).toHaveURL(/\/products\/tarot\/profile$/);
  await expect(page.getByText("Мой профиль", { exact: true })).toBeVisible();
  expect(writes).toEqual([]);
  await page.getByRole("button", { name: "Подтвердить профиль" }).click();
  await expect(page).toHaveURL(/\/products\/tarot$/);
  await page.getByRole("textbox", { name: "Ваш вопрос" }).fill("Что учесть?");
  await expect(
    page.getByRole("button", { name: "Сделать расклад" }),
  ).toBeEnabled();
  expect(writes).toEqual([{ profile_id: id }]);
});
