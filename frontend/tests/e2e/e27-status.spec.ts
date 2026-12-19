import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
const url = `/products/tarot/readings/${id}`;
const api = `**/api/v1/tarot/readings/${id}`;
const reading = {
  id,
  kind: "daily",
  spread: "daily",
  question: null,
  day_msk: "2026-01-10",
  created_at: "2026-01-10T09:00:00+03:00",
  state: "queued",
  attempt: 1,
  cards: [
    {
      id: "fool",
      name: "Шут",
      position: 1,
      label: "Карта дня",
      reversed: true,
    },
  ],
  journal: { revision: 1, note: null, favorite: false },
  body: null,
  failure: null,
};

test("daily quips stay readable for six seconds without slowing status polls", async ({
  page,
}) => {
  await mockE22Child(page);
  let reads = 0;
  let phase: "pending" | "ready" = "pending";
  await page.route(api, (route) => {
    reads++;
    return route.fulfill({
      json: {
        ...reading,
        state: phase === "ready" ? "ready" : reading.state,
        body: phase === "ready" ? "Ответ без задержки." : null,
        cards: [{ ...reading.cards[0], name: `Карта ${reads}` }],
      },
    });
  });
  await page.clock.install();
  await page.goto(url);
  const quip = page.getByTestId("tarot-quip");
  await expect(quip).toBeVisible({ timeout: 3500 });
  await expect(quip).toHaveAttribute("aria-hidden", "true");
  await expect(
    page.locator('[aria-live] [data-testid="tarot-quip"]'),
  ).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await expect(
    page
      .getByRole("region", { name: "Состояние трактовки" })
      .getByRole("button"),
  ).toHaveCount(0);
  await page.clock.pauseAt(
    new Date(await page.evaluate(() => Date.now() + 1000)),
  );
  const initial = reads;
  const height = (await quip.boundingBox())!.height;
  const lines = [await quip.innerText()];
  async function checkPoll(ms: number, rotates: boolean) {
    const next = reads + 1;
    await page.clock.fastForward(ms);
    // The marker proves React has consumed the response before checking the phrase.
    await expect(
      page.getByText(`Карта ${next}`, { exact: true }),
    ).toBeVisible();
    expect(reads).toBe(next);
    const line = await quip.innerText();
    if (rotates) {
      expect(line).not.toBe(lines.at(-1));
      lines.push(line);
    } else {
      expect(line).toBe(lines.at(-1));
    }
    expect((await quip.boundingBox())!.height).toBe(height);
    expect(
      await quip.evaluate(
        (el) =>
          el.scrollWidth <= el.clientWidth &&
          el.scrollHeight <= el.clientHeight,
      ),
    ).toBe(true);
  }
  await checkPoll(2100, false);
  await checkPoll(2100, false);
  await checkPoll(2100, true);
  await checkPoll(31_000, true);
  await page.clock.fastForward(2100);
  expect(reads).toBe(initial + 4);
  while (lines.length < 13) {
    await checkPoll(lines.length === 3 ? 3100 : 5100, false);
    await checkPoll(5100, true);
  }
  expect(new Set(lines.slice(0, 12)).size).toBe(12);
  phase = "ready";
  const next = reads + 1;
  await page.clock.fastForward(5100);
  await expect(page.getByText("Ответ без задержки.")).toBeVisible();
  await expect(quip).toHaveCount(0);
  expect(reads).toBe(next);
});

test("a failed status GET keeps the cards and manual recovery is read-only", async ({
  page,
}) => {
  await mockE22Child(page);
  let phase: "initial" | "offline" | "ready" = "initial";
  const methods: string[] = [];
  await page.route(`${api}**`, (route) => {
    methods.push(route.request().method());
    if (phase === "offline") return route.abort("failed");
    return route.fulfill({
      json:
        phase === "ready"
          ? { ...reading, state: "ready", body: "Восстановлено чтением." }
          : reading,
    });
  });
  await page.goto(url);
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  phase = "offline";
  await expect(
    page.getByText("Не удалось загрузить запись.", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(page.getByTestId("tarot-quip")).toHaveCount(0);
  phase = "ready";
  const check = page.getByRole("button", { name: "Проверить ещё раз" });
  await check.click();
  await expect(check).toHaveCount(0);
  await expect(
    page.getByText("Восстановлено чтением.", { exact: true }),
  ).toBeVisible();
  expect(new Set(methods)).toEqual(new Set(["GET"]));
});

test("status polls one request at a time, pauses while hidden and stops when ready", async ({
  page,
}) => {
  await mockE22Child(page);
  await page.addInitScript(() => {
    let state = "visible";
    Object.defineProperty(document, "visibilityState", { get: () => state });
    document.addEventListener("e27-visibility", (event) => {
      state = (event as CustomEvent<string>).detail;
      document.dispatchEvent(new Event("visibilitychange"));
    });
  });
  let reads = 0;
  let phase: "initial" | "held" | "ready" = "initial";
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  const held = { promise, resolve: release };
  await page.route(api, async (route) => {
    expect(route.request().method()).toBe("GET");
    reads += 1;
    const responsePhase = phase;
    if (responsePhase === "held") await held.promise;
    return route.fulfill({
      json:
        responsePhase === "ready"
          ? { ...reading, state: "ready", body: "Готовый ответ." }
          : reading,
    });
  });
  await page.clock.install();
  await page.goto(url);
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  const quip = page.getByTestId("tarot-quip");
  await expect(quip).toBeVisible();
  const first = await quip.innerText();
  const initial = reads;
  phase = "held";
  try {
    await page.clock.fastForward(2_100);
    await expect.poll(() => reads, { timeout: 3500 }).toBe(initial + 1);
    await page.clock.fastForward(10_000);
    expect(reads).toBe(initial + 1);
    await page.evaluate(() =>
      document.dispatchEvent(
        new CustomEvent("e27-visibility", { detail: "hidden" }),
      ),
    );
  } finally {
    held.resolve();
  }
  await page.clock.fastForward(10_000);
  expect(reads).toBe(initial + 1);
  expect(await quip.innerText()).toBe(first);
  phase = "ready";
  await page.evaluate(() =>
    document.dispatchEvent(
      new CustomEvent("e27-visibility", { detail: "visible" }),
    ),
  );
  await expect(page.getByText("Готовый ответ.", { exact: true })).toBeVisible();
  await page.clock.fastForward(30_000);
  expect(reads).toBe(initial + 2);
});

test("failed interpretation waits for retry time and replays a lost retry with the same key", async ({
  page,
}) => {
  await mockE22Child(page);
  const start = Date.parse("2026-01-10T09:00:00+03:00");
  await page.clock.install({ time: new Date(start) });
  const failed = {
    ...reading,
    state: "failed",
    failure: {
      code: "outcome_unknown",
      retry_after: new Date(start + 60_000).toISOString(),
    },
  };
  const writes: unknown[] = [];
  let accepted = false;
  await page.route(api, (route) =>
    route.fulfill({
      json: accepted
        ? { ...reading, attempt: 2, state: "ready", body: "Новая трактовка." }
        : failed,
    }),
  );
  await page.route(`${api}/retry`, (route) => {
    expect(route.request().method()).toBe("POST");
    writes.push({
      key: route.request().headers()["idempotency-key"],
      body: route.request().postDataJSON(),
    });
    if (writes.length === 1) return route.abort("failed");
    accepted = true;
    return route.fulfill({ json: { ...reading, attempt: 2 }, status: 200 });
  });
  await page.goto(url);
  const retry = page.getByRole("button", {
    name: "Получить трактовку повторно",
  });
  await expect(retry).toBeDisabled();
  await expect(
    page.getByRole("button", { name: /Обновить статус|Проверить ещё раз/ }),
  ).toHaveCount(0);
  expect(writes).toEqual([]);
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId("tarot-quip")).toHaveCount(0);
  await retry.click();
  await expect(page.getByText(/Связь прервалась/)).toBeVisible();
  await page
    .getByRole("button", { name: "Повторить запрос трактовки" })
    .click();
  await expect(page.getByTestId("tarot-quip")).toBeVisible();
  await expect(
    page.getByText("Новая трактовка.", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Шут", { exact: true })).toBeVisible();
  await expect(page.getByText("Перевёрнутая", { exact: true })).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[0]).toMatchObject({
    key: expect.any(String),
    body: { expected_attempt: 1 },
  });
  expect(writes[1]).toEqual(writes[0]);
  await expect(page).toHaveURL(new RegExp(`/readings/${id}$`));
});
