import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

const id = "4479ed0d-4054-4b24-8abd-07ec29625517";
const spreadId = "a373c180-30c0-4de5-b511-86e650b4a1f2";
const root = "/products/tarot";
const cards = [
  { id: "M00", name: "Шут", reversed: true, position: 1, label: "Начало" },
  {
    id: "C13",
    name: "Король Пентаклей",
    reversed: false,
    position: 2,
    label: "Контекст",
  },
  {
    id: "S14",
    name: "Королева Мечей",
    reversed: false,
    position: 3,
    label: "Вектор",
  },
];
const daily = {
  id,
  kind: "daily",
  spread: "daily",
  question: null,
  day_msk: "2026-01-10",
  created_at: "2026-01-10T12:00:00Z",
  cards: [cards[0]],
  state: "queued",
  favorite: false,
};
const spread = {
  ...daily,
  id: spreadId,
  kind: "question",
  spread: "situation",
  question: "Что проверить?",
  cards,
};

test("real Tarot artwork is consistent across the day, journal and saved reading", async ({
  page,
}) => {
  if ((page.viewportSize()?.width ?? 0) < 768)
    await page.setViewportSize({ width: 360, height: 800 });
  await mockE22Child(page);
  await page.clock.setFixedTime(new Date("2026-01-10T12:30:00Z"));
  const writes: string[] = [];
  const reads: string[] = [];
  const artworkRequests: { url: string; referer?: string }[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.startsWith("/tarot/deck-v1/")) {
      artworkRequests.push({
        url: request.url(),
        referer: request.headers().referer,
      });
    }
  });
  let failed = false;
  let opened = false;
  await page.route("**/api/v1/tarot/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET") {
      writes.push(request.method());
      return route.abort();
    }
    reads.push(path);
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          generation_enabled: true,
          day_msk: daily.day_msk,
          daily_id: opened ? id : null,
          question_id: null,
          resets_at: "2026-01-11T00:00:00+03:00",
          profile_status: "ready",
          profiles: [],
        },
      });
    if (path.endsWith("/journal"))
      return route.fulfill({ json: { items: [spread], next_cursor: null } });
    return route.fulfill({
      json: {
        ...(path.endsWith(spreadId) ? spread : daily),
        state: failed ? "failed" : "queued",
        attempt: 1,
        body: null,
        failure: null,
        journal: { revision: 1, note: null, favorite: false },
      },
    });
  });
  const image = (card: string) =>
    page.locator(`img[src$="/tarot/deck-v1/${card}.webp"]`);
  const checkArt = async (card: string) => {
    await expect(image(card)).toBeVisible();
    await expect
      .poll(() =>
        image(card).evaluate(
          (element: HTMLImageElement) => element.naturalWidth,
        ),
      )
      .toBeGreaterThan(0);
  };
  const inspectCard = async (surface: "daily" | "reading" | "journal") => {
    const url = page.url();
    const trigger = page.getByRole("button", { name: "Увеличить карту: Шут" });
    await expect(trigger).toBeVisible();
    const preview = (await trigger.locator("img").boundingBox())!;
    const dialog = page.getByRole("dialog", { name: "Шут" });
    await expect(dialog).toHaveCount(0);
    if (surface === "reading") {
      await trigger.focus();
      await page.keyboard.press("Enter");
    } else await trigger.click();
    await expect(dialog).toBeVisible();
    const close = dialog.getByRole("button", { name: "Закрыть" });
    await expect(close).toBeFocused();
    await trigger.evaluate((button: HTMLButtonElement) => button.focus());
    await expect(close).toBeFocused();
    const large = dialog.locator('img[src$="/tarot/deck-v1/M00.webp"]');
    await expect
      .poll(() => large.evaluate((img: HTMLImageElement) => img.naturalWidth))
      .toBeGreaterThan(0);
    await expect(large).toHaveCSS("rotate", "180deg");
    await expect(
      dialog.getByText("Перевёрнутая", { exact: true }),
    ).toBeVisible();
    const rect = (await large.boundingBox())!;
    const viewport = page.viewportSize()!;
    expect(rect.width).toBeGreaterThan(preview.width * 1.15);
    expect(rect.x).toBeGreaterThanOrEqual(0);
    expect(rect.x + rect.width).toBeLessThanOrEqual(viewport.width + 1);
    expect(rect.y + rect.height).toBeLessThanOrEqual(viewport.height + 1);
    if (surface === "reading") {
      if (process.env.E27_ARTWORK_SCREENSHOTS) {
        await page.screenshot({
          path: test.info().outputPath("enlarged-card.png"),
        });
      }
      await large.click();
      await expect(dialog).toBeVisible();
      await page.keyboard.press("Escape");
    } else if (surface === "daily") await close.click();
    else await page.mouse.click(2, 2);
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await expect(page).toHaveURL(url);
  };
  await page.goto(`${root}?tab=daily`);
  await expect(
    page.getByRole("button", { name: "Открыть карту дня" }),
  ).toBeVisible();
  await expect(image("M00")).toHaveCount(0);
  expect(reads.some((path) => path.includes("/readings/"))).toBe(false);
  opened = true;
  await page.reload();
  await expect(
    page.getByRole("link", { name: "Посмотреть карту дня" }),
  ).toBeVisible();
  await checkArt("M00");
  await expect(image("M00")).toHaveCSS("rotate", "180deg");
  await expect(page.getByText("Перевёрнутая", { exact: true })).toBeVisible();
  await inspectCard("daily");
  await page.getByRole("link", { name: "Посмотреть карту дня" }).click();
  await expect(
    page.getByRole("list", { name: "Карты расклада" }).locator("img"),
  ).toHaveCount(1);
  await checkArt("M00");
  await page.goto(`${root}?tab=journal`);
  await expect(page.getByText(spread.question, { exact: true })).toBeVisible();
  for (const card of cards) await checkArt(card.id);
  const originalViewport = page.viewportSize()!;
  if (originalViewport.width > 1000)
    await page.setViewportSize({ width: 820, height: 900 });
  await inspectCard("journal");
  await page.setViewportSize(originalViewport);
  await page.getByRole("link", { name: /Что проверить\?/ }).click();
  await expect(
    page.getByRole("heading", { name: spread.question }),
  ).toBeVisible();
  const images = page
    .getByRole("list", { name: "Карты расклада" })
    .locator("img");
  await expect(images).toHaveCount(3);
  await inspectCard("reading");
  for (const [index, card] of cards.entries())
    await expect(images.nth(index)).toHaveAttribute(
      "src",
      new RegExp(`/${card.id}\\.webp$`),
    );
  await expect(
    page.getByText("Оцениваем расклад и готовим ответ."),
  ).toBeVisible();
  failed = true;
  await page.reload();
  await expect(
    page.getByText("Не удалось подготовить трактовку. Карты сохранены."),
  ).toBeVisible();
  for (const card of cards) await checkArt(card.id);
  await expect(image("M00")).toHaveCSS("rotate", "180deg");
  await page.route("**/tarot/deck-v1/M00.webp", (route) =>
    route.fulfill({ contentType: "image/webp", body: "not a WebP" }),
  );
  await page.reload();
  const first = page
    .getByRole("list", { name: "Карты расклада" })
    .getByRole("listitem")
    .first();
  await expect(first).toContainText("1. Начало");
  await expect(first).toContainText("Шут");
  await expect(first).toContainText("Перевёрнутая");
  await expect(first.locator("img")).toHaveCount(0);
  await expect(
    first.getByRole("button", { name: "Увеличить карту: Шут" }),
  ).toHaveCount(0);
  await checkArt("C13");
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    .toBe(true);
  expect(writes).toEqual([]);
  expect(artworkRequests.length).toBeGreaterThanOrEqual(cards.length);
  for (const { url, referer } of artworkRequests) {
    expect(new URL(url).origin).toBe(new URL(page.url()).origin);
    expect(new URL(url).search).toBe("");
    expect(referer).toBeUndefined();
  }
});
