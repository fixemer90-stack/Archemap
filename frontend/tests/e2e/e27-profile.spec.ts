import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

test("an obsolete natal snapshot does not require a separate confirmation screen", async ({
  page,
}) => {
  await mockE22Child(page);
  const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
  const writes: unknown[] = [];

  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          generation_enabled: true,
          profile_status: "confirm",
          profiles: [{ id, label: "Мой профиль" }],
          question_id: null,
          daily_id: null,
          day_msk: "2026-01-10",
          resets_at: "2026-01-11T00:00:00+03:00",
        },
      });
    expect(path).toBe("/api/v1/tarot/readings");
    expect(request.method()).toBe("POST");
    writes.push(request.postDataJSON());
    return route.fulfill({
      status: 409,
      json: {
        detail: {
          code: "profile_required",
          action: "complete",
          profile_id: id,
        },
      },
    });
  });
  await page.goto("/products/tarot");
  await page.getByRole("textbox", { name: "Ваш вопрос" }).fill("Что учесть?");
  expect(writes).toEqual([]);
  await page.getByRole("button", { name: "Сделать расклад" }).click();
  await expect(
    page.getByRole("link", { name: "Завершить профиль" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Проверить данные профиля" }),
  ).toHaveCount(0);
  expect(writes).toEqual([{ question: "Что учесть?", spread: "single" }]);
});

test("an account without a natal profile can complete it without creating a reading", async ({
  page,
}) => {
  await mockE22Child(page);
  let created = false;
  const writes: string[] = [];
  await page.route("**/api/v1/tarot/overview", (route) =>
    route.fulfill({
      json: {
        generation_enabled: true,
        profile_status: created ? "confirm" : "complete",
        profiles: [],
        question_id: null,
        daily_id: null,
        day_msk: "2026-01-10",
        resets_at: "2026-01-11T00:00:00+03:00",
      },
    }),
  );
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/api\/v1\/(tarot|profiles)/.test(request.url())
    )
      writes.push(new URL(request.url()).pathname);
  });
  await page.route("**/api/v1/profiles/geocode?*", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            display_name: "Москва, Россия",
            latitude: 55.75,
            longitude: 37.61,
            timezone: "Europe/Moscow",
          },
        ],
      },
    }),
  );
  await page.route("**/api/v1/profiles", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      name: "Тест",
      birth_date: "1990-01-15",
      birth_time: null,
      birth_time_accuracy: "unknown",
      birth_place: "Москва, Россия",
      latitude: 55.75,
      longitude: 37.61,
      timezone: "Europe/Moscow",
    });
    created = true;
    return route.fulfill({
      status: 201,
      json: { id: "4479ed0d-4054-4b24-8abd-07ec29625517" },
    });
  });
  await page.goto("/products/tarot");
  await page.getByRole("link", { name: "Завершить профиль" }).click();
  await expect(
    page.getByRole("heading", { name: "Данные рождения" }),
  ).toBeVisible();
  expect(writes).toEqual([]);
  await page.getByLabel("Имя", { exact: true }).fill("Тест");
  await page.getByLabel("Дата рождения").fill("1990-01-15");
  await page.getByLabel("Место рождения").fill("Москва");
  await page.getByRole("button", { name: "Найти место" }).click();
  await page.getByRole("button", { name: "Москва, Россия" }).click();
  await page.getByRole("button", { name: "Сохранить профиль" }).click();
  await expect(page).toHaveURL(/\/products\/tarot$/);
  await page.getByRole("textbox", { name: "Ваш вопрос" }).fill("Что учесть?");
  await expect(
    page.getByRole("button", { name: "Сделать расклад" }),
  ).toBeEnabled();
  expect(writes).toEqual(["/api/v1/profiles"]);
});
