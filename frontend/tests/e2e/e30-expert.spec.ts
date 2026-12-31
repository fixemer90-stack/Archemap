import { openSavedSelf } from "./support/e29-self-graphics";
import { expect, test } from "./support/test";
const title = "Почему бывает трудно выбрать своё дело";
const blocks = [
  ["h1", title],
  ["paragraph", "Вам может быть важно сначала разобраться."],
  ["h2", "Выбор"],
  ["paragraph", "Новый вопрос."],
  ["h3", "Когда стоит подождать"],
  ["paragraph", "Не всё нужно решать сразу."],
  ["h2", "Выбор"],
  ["paragraph", "И всё же решать вам."],
  ["list", "- Один\n- Два"],
  ["paragraph", '<img src="/probe"> [текст](https://example.invalid)'],
].map(([kind, text], i) => ({ id: i + 1, kind, text }));
const doc = {
  title,
  blocks,
  outline: {
    title_id: 1,
    introduction: [2],
    chapters: [
      { heading_id: 3, body: [4], subsections: [{ heading_id: 5, body: [6] }] },
      { heading_id: 7, body: [8, 9, 10], subsections: [] },
    ],
  },
};
for (const width of [1440, 1137, 1136, 1135, 820, 320])
  test(`Свободные главы ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 790 });
    const extra = await openSavedSelf(
      page,
      width === 820 ? "light" : "dark",
      false,
      false,
      doc,
    );
    await expect(
      page.getByRole("heading", { level: 1, name: title }),
    ).toBeVisible();
    const body = page.locator("[data-expert-block]");
    await expect(body).toHaveCount(blocks.length);
    expect(await body.allTextContents()).toEqual(blocks.map((b) => b.text));
    await expect(
      page.locator("[data-expert-block] img, [data-expert-block] a"),
    ).toHaveCount(0);
    await expect(
      page.getByRole("heading", { level: 3, name: blocks[4].text }),
    ).toBeVisible();
    await page.screenshot({
      path: test.info().outputPath(`expert-${width}.png`),
    });
    const menu = page.getByRole("button", { name: /Главы ·/ });
    if (await menu.isVisible()) await menu.press("Enter");
    const last = page
      .getByRole("navigation", { name: "Разделы отчёта" })
      .getByRole("link", { name: "Выбор" })
      .last();
    await last.press("Enter");
    await expect(page.locator("#self-section-block-7")).toBeFocused();
    await expect(page.locator("#self-section-block-7 h2")).toBeInViewport();
    await expect(page.locator("#self-calculation")).toHaveCount(1);
    await expect(page.locator("[data-aspect-row]")).toHaveCount(9);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect(extra).toEqual([]);
  });
test("Текст без заголовков", async ({ page }) => {
  await openSavedSelf(page, "light", false, false, {
    title: "Натальный портрет личности",
    blocks: [{ id: 1, kind: "paragraph", text: "Только один абзац." }],
    outline: { title_id: null, introduction: [1], chapters: [] },
  });
  await expect(page.getByText("Только один абзац.")).toBeVisible();
  await expect(page.locator("[data-self-toolbar]")).toHaveCount(0);
  await expect(
    page.getByRole("heading", { level: 1, name: "Натальный портрет личности" }),
  ).toBeVisible();
});
test("Выделение в списке", async ({ page }) => {
  const marked = blocks.map((b) =>
    b.id === 9
      ? { ...b, text: "- **Пример.** <b>текст</b>\n- *Важно* и `**код**`" }
      : b,
  );
  await openSavedSelf(page, "dark", false, false, { ...doc, blocks: marked });
  const list = page.locator('[data-expert-block="9"]');
  await expect(list).toBeVisible();
  expect(await list.textContent()).toBe(
    "- Пример. <b>текст</b>\n- Важно и `**код**`",
  );
  await expect(list.locator("strong")).toHaveText("Пример.");
  await expect(list.locator("em")).toHaveText("Важно");
  await expect(list.locator("b")).toHaveCount(0);
});
test("Закладка вступления не становится главой", async ({ page }) => {
  await page.addInitScript(() =>
    localStorage.setItem(
      "self:place:" +
        JSON.stringify([
          "user-1",
          "profile-1",
          "00000000-0000-4000-8000-000000000029",
        ]),
      JSON.stringify({ key: "introduction", paragraph: 0 }),
    ),
  );
  await openSavedSelf(page, "dark", false, false, doc);
  await page
    .getByRole("button", { name: "Продолжить · Вступление" })
    .press("Enter", { timeout: 3500 });
  await expect(page.locator('[data-expert-block="2"]')).toBeFocused();
  await expect(
    page.locator('a[href="#self-section-introduction"]'),
  ).toHaveCount(0);
});
