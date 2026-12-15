import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

const formPath = "/products/tarot";
const previous = "4479ed0d-4054-4b24-8abd-07ec29625517";
const accepted = "a373c180-30c0-4de5-b511-86e650b4a1f2";
const original = "  Что ждёт?\nСледующая строка  ";
const overview = {
  generation_enabled: true,
  day_msk: "2026-01-10",
  resets_at: "2026-01-11T00:00:00+03:00",
  profile_status: "ready",
  profiles: [],
  question_id: null,
  daily_id: null,
};
const reading = {
  id: accepted,
  kind: "question",
  spread: "situation",
  question: original,
  day_msk: "2026-01-10",
  created_at: "2026-01-10T09:00:00+03:00",
  state: "queued",
  attempt: 1,
  cards: [
    {
      id: "fool",
      name: "Шут",
      position: 1,
      label: "Ситуация",
      reversed: false,
    },
  ],
  journal: { revision: 1, note: null, favorite: false },
  body: null,
  failure: null,
};

test("the repeat dialog preserves the exact question, restores focus and opens the previous reading without a write", async ({
  page,
}) => {
  await mockE22Child(page);
  const bodies: unknown[] = [];
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/overview")) return route.fulfill({ json: overview });
    if (path.endsWith("/readings") && request.method() === "POST") {
      bodies.push(request.postDataJSON());
      return route.fulfill({
        status: 409,
        json: { detail: { code: "repeat_question", previous_id: previous } },
      });
    }
    if (path.endsWith(previous) && request.method() === "GET")
      return route.fulfill({
        json: {
          ...reading,
          id: previous,
          state: "ready",
          body: "Предыдущий ответ.",
        },
      });
    throw new Error(`Unexpected ${request.method()} ${path}`);
  });
  await page.goto(formPath);
  const input = page.getByRole("textbox", { name: "Ваш вопрос" });
  const submit = page.getByRole("button", { name: "Сделать расклад" });
  await input.fill(" \n  ");
  await expect(submit).toBeDisabled();
  await input.fill(original);
  await page.getByRole("radio", { name: /Ситуация/ }).check();
  await submit.click();
  const dialog = page.getByRole("dialog", {
    name: "Вы уже задавали этот вопрос",
  });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(input).toBeFocused();
  await expect(input).toHaveValue(original);
  await input.fill(`${original}!`);
  await submit.click();
  await dialog
    .getByRole("link", { name: "Открыть предыдущий расклад" })
    .click();
  await expect(
    page.getByText("Предыдущий ответ.", { exact: true }),
  ).toBeVisible();
  expect(bodies).toEqual([
    { question: original, spread: "situation" },
    { question: `${original}!`, spread: "situation" },
  ]);
  expect(page.url()).not.toContain(encodeURIComponent("Что ждёт?"));
});

test("confirmation uses a new key, retries the same intent after lost response and shows cards before GET", async ({
  page,
}) => {
  await mockE22Child(page);
  const writes: { key: string | undefined; body: unknown }[] = [];
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  const hold = { promise, resolve: release };
  await page.route("**/api/v1/tarot/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/overview")) return route.fulfill({ json: overview });
    if (path.endsWith("/readings") && request.method() === "POST") {
      writes.push({
        key: request.headers()["idempotency-key"],
        body: request.postDataJSON(),
      });
      if (writes.length === 1)
        return route.fulfill({
          status: 409,
          json: { detail: { code: "repeat_question", previous_id: previous } },
        });
      if (writes.length === 2) return route.abort("failed");
      return route.fulfill({ status: 200, json: reading });
    }
    if (path.endsWith(accepted) && request.method() === "GET") {
      await hold.promise;
      return route.fulfill({
        json: { ...reading, state: "ready", body: "Новая трактовка." },
      });
    }
    throw new Error(`Unexpected ${request.method()} ${path}`);
  });
  try {
    await page.goto(formPath);
    await page.getByRole("textbox", { name: "Ваш вопрос" }).fill(original);
    await page.getByRole("radio", { name: /Ситуация/ }).check();
    await page.getByRole("button", { name: "Сделать расклад" }).click();
    await page.getByRole("button", { name: "Всё равно сделать новый" }).click();
    await expect(
      page.getByRole("alert").filter({ hasText: "Связь прервалась" }),
    ).toBeVisible();
    const readStarted = page.waitForRequest((request) =>
      request.url().endsWith(`/readings/${accepted}`),
    );
    await page.getByRole("button", { name: "Повторить запрос" }).click();
    await readStarted;
    await expect(page.getByText("Шут", { exact: true })).toBeVisible();
    await expect(
      page.getByText("Оцениваем расклад и готовим ответ."),
    ).toBeVisible();
    expect(writes).toHaveLength(3);
    expect(writes[0].key).toBeTruthy();
    expect(writes[1].key).toBeTruthy();
    expect(writes[0].key).not.toEqual(writes[1].key);
    expect(writes[1].body).toEqual({
      question: original,
      spread: "situation",
      repeat_of: previous,
    });
    expect(writes[2]).toEqual(writes[1]);
    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    ).toBe(true);
  } finally {
    hold.resolve();
  }
  await expect(
    page.getByText("Новая трактовка.", { exact: true }),
  ).toBeVisible();
});

test("repeat confirmation respects the daily limit and keeps the previous reading reachable", async ({
  page,
}) => {
  await mockE22Child(page);
  let count = 0;
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/overview"))
      return route.fulfill({ json: { ...overview, question_id: accepted } });
    if (path.endsWith("/readings") && request.method() === "POST") {
      count += 1;
      if (count === 1)
        return route.fulfill({
          status: 409,
          json: { detail: { code: "repeat_question", previous_id: previous } },
        });
      return route.fulfill({
        status: 429,
        json: {
          detail: {
            code: "daily_limit",
            reading_id: accepted,
            resets_at: overview.resets_at,
          },
        },
      });
    }
    throw new Error(`Unexpected ${request.method()} ${path}`);
  });
  await page.goto(formPath);
  await page.getByRole("textbox", { name: "Ваш вопрос" }).fill(original);
  await page.getByRole("button", { name: "Сделать расклад" }).click();
  await page.getByRole("button", { name: "Всё равно сделать новый" }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "На сегодня обычный расклад уже сделан." }),
  ).toBeVisible();
  await expect(page.getByText(/00:00 МСК/)).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Открыть сегодняшний расклад" }),
  ).toHaveAttribute("href", `/products/tarot/readings/${accepted}`);
  await expect(
    page.getByRole("link", { name: "Открыть предыдущий расклад" }),
  ).toHaveAttribute("href", `/products/tarot/readings/${previous}`);
  expect(count).toBe(2);
});
