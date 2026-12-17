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

for (const daily of [false, true]) {
  const path = daily ? "/products/tarot?tab=daily" : "/products/tarot";
  const action = daily ? "Открыть карту дня" : "Сделать расклад";
  test(`${action}: completing a missing profile returns without a reading`, async ({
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
          server_now: "2026-01-10T12:00:00+03:00",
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
    await page.goto(path);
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
    await expect(page).toHaveURL(path);
    if (!daily)
      await page
        .getByRole("textbox", { name: "Ваш вопрос" })
        .fill("Что учесть?");
    await expect(page.getByRole("button", { name: action })).toBeEnabled();
    expect(writes).toEqual(["/api/v1/profiles"]);
  });

  test(`${action}: selected profile survives lost POST; definitive 503 releases intent`, async ({
    page,
  }) => {
    await mockE22Child(page);
    const first = "4479ed0d-4054-4b24-8abd-07ec29625517";
    const second = "4479ed0d-4054-4b24-8abd-07ec29625518";
    const writes: { key: string; body: unknown }[] = [];
    await page.route("**/api/v1/tarot/**", (route) => {
      const request = route.request();
      const endpoint = new URL(request.url()).pathname;
      if (endpoint.endsWith("/overview"))
        return route.fulfill({
          json: {
            generation_enabled: true,
            profile_status: "select",
            profiles: [
              { id: first, label: "Первый" },
              { id: second, label: "Второй" },
            ],
            question_id: null,
            daily_id: null,
            day_msk: "2026-01-10",
            server_now: "2026-01-10T12:00:00+03:00",
            resets_at: "2026-01-11T00:00:00+03:00",
          },
        });
      expect(endpoint).toBe(`/api/v1/tarot/${daily ? "daily" : "readings"}`);
      expect(request.method()).toBe("POST");
      writes.push({
        key: request.headers()["idempotency-key"],
        body: request.postDataJSON(),
      });
      if (writes.length === 1) return route.abort("failed");
      if (!daily && writes.length === 3)
        return route.fulfill({
          status: 429,
          json: {
            detail: {
              code: "daily_limit",
              reading_id: "4479ed0d-4054-4b24-8abd-07ec29625519",
              resets_at: "2026-01-11T00:00:00+03:00",
            },
          },
        });
      return route.fulfill({
        status: 503,
        json: { detail: { code: "generation_unavailable" } },
      });
    });
    await page.goto(path);
    const question = page.getByRole("textbox", { name: "Ваш вопрос" });
    if (!daily) await question.fill("Что учесть?");
    const submit = page.getByRole("button", { name: action });
    const select = page.getByRole("combobox", { name: "Натальный профиль" });
    await expect(submit).toBeDisabled();
    await select.selectOption({ label: "Второй" });
    await expect(submit).toBeEnabled();
    expect(writes).toEqual([]);
    await submit.click();
    const retry = page.getByRole("button", { name: "Повторить запрос" });
    await expect(retry).toBeVisible();
    await expect(select).toBeDisabled();
    if (!daily) await expect(question).not.toBeEditable();
    const fields = daily ? {} : { question: "Что учесть?", spread: "single" };
    expect(writes).toEqual([
      {
        key: expect.stringMatching(/.+/),
        body: { ...fields, profile_id: second },
      },
    ]);
    await retry.click();
    await expect(
      page.getByText(
        daily
          ? "Открытие новой карты сейчас недоступно."
          : "Создание раскладов сейчас недоступно. Дневник можно открыть.",
      ),
    ).toBeVisible();
    await expect(retry).toHaveCount(0);
    await expect(select).toBeEnabled();
    await expect(
      page.getByText(/На сегодня обычный расклад уже сделан/),
    ).toHaveCount(0);
    expect(writes).toEqual([writes[0], writes[0]]);
    if (!daily) {
      await select.selectOption(first);
      await submit.click();
      await expect(
        page.getByText(/Следующий расклад: .*00:00 МСК/),
      ).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Открыть сегодняшний расклад" }),
      ).toHaveAttribute(
        "href",
        "/products/tarot/readings/4479ed0d-4054-4b24-8abd-07ec29625519",
      );
      expect(writes).toHaveLength(3);
      expect(writes[2].key).toBeTruthy();
      expect(writes[2].key).not.toBe(writes[0].key);
      expect(writes[2].body).toEqual({ ...fields, profile_id: first });
    }
  });
}
