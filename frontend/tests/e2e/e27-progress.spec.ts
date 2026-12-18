import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

test("keyboard draw announces three saved cards before delayed interpretation and survives reload", async ({
  page,
}, info) => {
  const mobile = info.project.name.includes("mobile");
  await page.setViewportSize({ width: mobile ? 360 : 1440, height: 900 });
  await mockE22Child(page);
  const id = "a373c180-30c0-4de5-b511-86e650b4a1f2";
  const question = "На что обратить внимание?";
  const cards = ["Шут", "Маг", "Верховная Жрица"].map((name, i) => ({
    id: `M0${i}`,
    name,
    position: i + 1,
    label: ["Ситуация", "Препятствие", "Совет"][i],
    reversed: i === 1,
  }));
  const reading = {
    id,
    question,
    cards,
    kind: "question",
    spread: "situation",
    attempt: 1,
    state: "queued",
    body: null,
    failure: null,
    day_msk: "2026-01-10",
    created_at: "2026-01-10T09:00:00+03:00",
    journal: { revision: 1, note: null, favorite: false },
  };
  const wait = "Оцениваем расклад и готовим ответ.";
  const body = `Начните с небольшого шага.\n\n${"Присмотритесь к тому, что меняется. ".repeat(300)}Конец трактовки.`;
  let posts = 0,
    reads = 0,
    started = 0;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/tarot/**", async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          generation_enabled: true,
          profile_status: "ready",
          profiles: [],
          daily_id: null,
          question_id: null,
          day_msk: reading.day_msk,
          resets_at: "2026-01-11T00:00:00+03:00",
        },
      });
    if (req.method() === "POST") {
      expect(path).toBe("/api/v1/tarot/readings");
      expect(req.postDataJSON()).toEqual({ spread: "situation", question });
      posts++;
      started = Date.now();
      return route.fulfill({ status: 202, json: reading });
    }
    expect(path).toBe(`/api/v1/tarot/readings/${id}`);
    reads++;
    await gate;
    return route.fulfill({
      json:
        Date.now() - started < 10000
          ? reading
          : { ...reading, state: "ready", body },
    });
  });
  await page.goto("/products/tarot");
  const input = page.getByRole("textbox", { name: "Ваш вопрос" });
  await input.fill(question);
  await input.press("Tab");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("radio", { name: /Ситуация/ })).toBeChecked();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Сделать расклад" }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  const list = page.getByRole("list", { name: "Карты расклада" });
  const items = list.getByRole("listitem");
  const status = page
    .locator("[role=status][aria-live=polite][aria-atomic=true]")
    .filter({ hasText: wait });
  try {
    await expect(items).toHaveCount(3);
    await expect(page.getByTestId("tarot-quip")).toBeVisible();
    await expect(status).toBeVisible({ timeout: 3000 });
    for (const [i, c] of cards.entries()) {
      await expect(items.nth(i)).toContainText(`${c.position}. ${c.label}`);
      await expect(items.nth(i)).toContainText(c.name);
      await expect(items.nth(i)).toContainText(
        c.reversed ? "Перевёрнутая" : "Прямая",
      );
    }
    const boxes = await items.evaluateAll((els) =>
      els.map((e) => e.getBoundingClientRect().toJSON()),
    );
    for (const [i, b] of boxes.entries()) {
      expect(b.left).toBeGreaterThanOrEqual(0);
      expect(b.right).toBeLessThanOrEqual(mobile ? 360 : 1440);
      if (i)
        expect(mobile ? b.top : b.left).toBeGreaterThanOrEqual(
          mobile ? boxes[i - 1].bottom : boxes[i - 1].right,
        );
    }
    expect(Date.now() - started).toBeLessThan(10000);
    await status.evaluate((el) => el.setAttribute("data-t08", "same"));
  } finally {
    release();
  }
  const answer = page.getByText(body, { exact: true });
  await expect(answer).toBeVisible({ timeout: 20000 });
  await expect(page.locator("[data-t08=same]")).toHaveText("Трактовка готова.");
  await expect(page.getByText(wait)).toHaveCount(0);
  await expect(page.getByTestId("tarot-quip")).toHaveCount(0);
  expect((await answer.boundingBox())!.y).toBeGreaterThan(
    (await items.last().boundingBox())!.y,
  );
  const saved = await items.allTextContents();
  const previous = reads;
  await page.reload();
  await expect(answer).toBeVisible();
  expect(reads).toBeGreaterThan(previous);
  expect(posts).toBe(1);
  expect(await items.allTextContents()).toEqual(saved);
});
