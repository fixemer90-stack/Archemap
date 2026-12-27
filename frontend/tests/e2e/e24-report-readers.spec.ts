import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { mockCareerApi } from "./support/mock-career";
import { mockE22Child } from "./support/mock-e22-child";
import { mockThemeMatrixApi, v2ReadyReport } from "./support/mock-theme";

const widths = [320, 360, 390, 430, 768, 820, 1440];
const wideLabel = "СверхдлиннаяНеразрывнаяРусскаяПодпись".repeat(3);

async function noOverflow(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(
    await page.evaluate(() => document.documentElement.clientWidth),
  );
}

async function returnIsReachable(page: Page, name: string) {
  const link = page.getByRole("link", { name, exact: true });
  await expect(link).toBeInViewport({ ratio: 1 });
  expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
}

async function contentsJump(page: Page) {
  const contents = page.getByText("Содержание отчёта", { exact: true });
  await contents.focus();
  await page.keyboard.press("Enter");
  const link = page
    .getByRole("navigation", { name: "Разделы отчёта" })
    .getByRole("link")
    .first();
  await expect(link).toBeVisible();
  const hash = (await link.getAttribute("href"))!;
  await link.focus();
  await page.keyboard.press("Enter");
  expect(new URL(page.url()).hash).toBe(hash);
  await expect(
    page.locator(`[id="${decodeURIComponent(hash.slice(1))}"]`),
  ).toBeFocused();
}

async function helpOpens(page: Page, trigger: Locator, touch: boolean) {
  if (touch) await trigger.tap();
  else {
    await trigger.focus();
    await page.keyboard.press("Enter");
  }
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  const close = dialog.getByRole("button", { name: "Закрыть" });
  await expect(close).toBeInViewport({ ratio: 1 });
  await expect(close).toBeFocused();
  if (touch) await close.tap();
  else await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
}

for (const width of widths) {
  const touch = width <= 430;
  test.describe(`${width}px`, () => {
    test.use({
      viewport: { width, height: touch ? 568 : 900 },
      hasTouch: touch,
    });

    test("Self: contents, local keyboard scrolling and help retain the ready report", async ({
      page,
    }) => {
      await mockThemeMatrixApi(page);
      const report = structuredClone(v2ReadyReport);
      report.profile.birth_place = wideLabel;
      report.infographic.calculation_layer.house_emphasis.bars[9].accent_weight = 5;
      await page.route("**/api/v1/astrotype-v2/reports/v2-report-1", (route) =>
        route.fulfill({ json: report }),
      );
      await page.goto("/report/v2/profile-1");
      await expect(
        page.getByRole("heading", { name: "Ваш внутренний рисунок" }),
      ).toBeVisible();
      await expect(page.getByText(wideLabel, { exact: true })).toBeVisible();
      await returnIsReachable(page, "В кабинет");
      await noOverflow(page);
      await contentsJump(page);
      const section = page.locator(
        '[data-v2-calculation-block="planet_positions"]',
      );
      await expect(
        section.getByText("Северный узел", { exact: true }),
      ).toBeVisible();
      await expect(section.getByText("25°", { exact: true })).toBeVisible();
      const scroller = section.getByRole("region", {
        name: "Положения планет",
      });
      if (width <= 820) {
        await expect(section.getByText(/Прокрутите таблицу/)).toBeVisible();
        await scroller.focus();
        await page.keyboard.press("ArrowRight");
        await expect
          .poll(() => scroller.evaluate((el) => el.scrollLeft))
          .toBeGreaterThan(0);
      }
      await helpOpens(
        page,
        section.getByRole("button", { name: "Пояснить термин: Планета" }),
        touch,
      );
      await expect(page.locator('[data-house-fill="4"]')).toHaveCSS(
        "height",
        "0px",
      );
      const houseCards = page.locator(
        '[data-v2-calculation-block="house_emphasis"]',
      );
      const houseNumber = houseCards
        .getByText(/^10\s+дом$/)
        .filter({ visible: true });
      await expect(houseNumber).toBeVisible();
      expect(
        await houseNumber.evaluate((el) => {
          const range = document.createRange();
          range.selectNodeContents(el);
          return new Set(Array.from(range.getClientRects(), (rect) => rect.top))
            .size;
        }),
      ).toBe(1);
      if (width <= 360) {
        const [label, description] = await houseNumber.evaluate((el) => [
          el.getBoundingClientRect().toJSON(),
          el.nextElementSibling!.getBoundingClientRect().toJSON(),
        ]);
        expect(description.top).toBeGreaterThanOrEqual(label.bottom);
        expect(description.width).toBeCloseTo(label.width, 0);
      }
      const values = page.getByText("Значения по домам", { exact: true });
      if (touch) await values.tap();
      else {
        await values.focus();
        await page.keyboard.press("Enter");
      }
      await expect(
        values.locator("..").getByText("0%", { exact: true }).first(),
      ).toBeVisible();
      const network = page.locator(
        '[data-v2-calculation-block="aspect_network"]',
      );
      const connections = network.getByText("Значения связей", { exact: true });
      if (touch) await connections.tap();
      else {
        await connections.focus();
        await page.keyboard.press("Enter");
      }
      const firstEdge = await network
        .locator("[data-aspect-edge]")
        .first()
        .getAttribute("aria-label");
      expect(firstEdge).toMatch(/сила .+, орб .+°/);
      await expect(network.getByRole("listitem").first()).toHaveText(
        firstEdge!,
      );
      await expect(page.locator('[data-balance-value="fire"]')).toHaveText(
        "50%",
      );
      await noOverflow(page);
    });

    test("Career: partial content, contents and tap/keyboard help", async ({
      page,
    }) => {
      await mockCareerApi(page, { reportStatus: "narrative_failed" });
      await page.goto("/products/career/report/report-1");
      const reader = page.locator(".career-reader");
      await expect(
        reader.getByText(/Часть пояснений временно недоступна/),
      ).toBeVisible();
      await expect(reader.locator("section[id]")).toHaveCount(10);
      await expect(
        reader.getByText(/Пояснение не удалось получить/),
      ).toBeVisible();
      await returnIsReachable(page, "Вернуться в Career");
      await contentsJump(page);
      await helpOpens(
        page,
        reader.locator('[data-career-term="Выраженность"]').first(),
        touch,
      );
      await noOverflow(page);
    });

    test("Child: long text and disclosures in the ready report", async ({
      page,
    }) => {
      await mockE22Child(page, {
        readerStatus: "ready",
        sectionOverrides: { current_age: { body: wideLabel } },
      });
      await page.goto("/reports/child/report-a");
      await expect(
        page.getByText("Отчёт готов.", { exact: true }),
      ).toBeVisible();
      await returnIsReachable(page, "К списку детей");
      await contentsJump(page);
      const body = page.getByText(wideLabel, { exact: true });
      await expect(body).toBeVisible();
      expect(await body.evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(
        await body.evaluate((el) => el.clientWidth),
      );
      const details = page
        .getByText("Основания и ограничения", { exact: true })
        .first();
      await details.focus();
      await page.keyboard.press("Enter");
      await expect(details.locator("..")).toHaveJSProperty("open", true);
      await noOverflow(page);
    });

    test("Self and Child: saved partial reports retain readable content", async ({
      page,
    }) => {
      await mockThemeMatrixApi(page);
      const report = structuredClone(v2ReadyReport);
      report.report.status = "partial";
      report.progress.status = "partial";
      await page.route("**/api/v1/astrotype-v2/reports/v2-report-1", (route) =>
        route.fulfill({ json: report }),
      );
      await page.goto("/report/v2/profile-1");
      await expect(
        page.getByRole("heading", { name: "Ваш внутренний рисунок" }),
      ).toBeVisible();
      await returnIsReachable(page, "В кабинет");
      await noOverflow(page);

      await mockE22Child(page, { readerStatus: "narrative_failed" });
      await page.goto("/reports/child/report-a");
      await expect(page.getByText(/Часть пояснений недоступна/)).toBeVisible();
      await expect(page.locator("[data-child-section]")).toHaveCount(15);
      await returnIsReachable(page, "К списку детей");
      await noOverflow(page);
    });

    test("locked and failed readers retain return and hide protected content", async ({
      page,
    }) => {
      await mockThemeMatrixApi(page);
      await page.goto("/report/v2/profile-error");
      await expect(
        page.getByText("Не удалось подготовить отчёт"),
      ).toBeVisible();
      await returnIsReachable(page, "В кабинет");
      await noOverflow(page);

      await page.route("**/api/v1/astrotype-v2/reports/v2-report-1", (route) =>
        route.fulfill({
          status: 402,
          json: { detail: "Доступ к натальному портрету закрыт" },
        }),
      );
      await page.goto("/report/v2/profile-1");
      await expect(
        page.getByText("Доступ к натальному портрету закрыт", { exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Обновить статус" }),
      ).toHaveCount(0);
      await expect(page.locator("[data-v2-reader]")).toHaveCount(0);
      await returnIsReachable(page, "В кабинет");
      await noOverflow(page);

      await page.route("**/api/v1/career/reports/report-1", (route) =>
        route.fulfill({ status: 402, json: { detail: "Доступ закрыт" } }),
      );
      await page.goto("/products/career/report/report-1");
      await expect(page.getByText(/Для чтения Career-отчёта/)).toBeVisible();
      await expect(page.locator(".career-reader")).toHaveCount(0);
      await returnIsReachable(page, "Вернуться в Career");
      await noOverflow(page);

      await mockE22Child(page, { access: 402 });
      await page.goto("/reports/child/report-a");
      await expect(
        page.getByRole("link", { name: "Посмотреть Plus" }),
      ).toBeVisible();
      await expect(page.locator("[data-child-section]")).toHaveCount(0);
      await returnIsReachable(page, "К списку детей");
      await noOverflow(page);
    });
  });
}
