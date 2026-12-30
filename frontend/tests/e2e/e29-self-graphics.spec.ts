import type { Locator } from "@playwright/test";
import { openSavedSelf } from "./support/e29-self-graphics";
import { expect, test } from "./support/test";

const layer = '[data-v2-reader-block="calculation_layer"]';
const block = (name: string) => `[data-v2-calculation-block="${name}"]`;

test("Self: no duplicate calculation rows", async ({ page }) => {
  await openSavedSelf(page, "dark");
  const calc = page.locator(layer);
  await expect(calc.locator("[data-aspect-row]")).toHaveCount(9);
  await expect(
    calc
      .locator("dl dd")
      .filter({ hasText: /Знак:|Аспект:|Дом:|Ретроградность:/ }),
  ).toHaveCount(0);
  await expect(calc.getByText("Данные расчёта")).toHaveCount(0);
  await calc
    .getByRole("button", { name: /К началу портрета|Вернуться к тексту/ })
    .click();
  await expect(page.locator("#self-section-core")).toBeInViewport();
});
test("Self: unique calculation details", async ({ page }) => {
  const unexpected = await openSavedSelf(page, "dark", false, true);
  const calc = page.locator(layer);
  const extra = calc.locator("details").filter({ hasText: "Данные расчёта" });
  await expect(extra.locator("dl")).toBeHidden();
  await extra.locator("summary").click();
  await expect(extra.locator("dl > div")).toHaveCount(2);
  await expect(extra).toContainText("12,543216°");
  await expect(extra).toContainText("Солнце, Меркурий, Марс, Юпитер");
  await expect(extra).not.toContainText(
    /40 %|Знак:|Аспект:|Дом:|Ретроградность:/,
  );
  const row = calc
    .locator("[data-aspect-row]")
    .filter({ hasText: "Венера — Луна" });
  await expect(row).toContainText("0,123456°");
  await expect(row).toContainText("расходящийся");
  await checkWidth(calc);
  expect(unexpected).toEqual([]);
});

async function checkFills(chart: Locator, kind: string) {
  const fills = await chart
    .locator(`[data-chart-fill="${kind}"]`)
    .evaluateAll((nodes) =>
      nodes.map((node) => {
        const { backgroundColor, backgroundImage, visibility, opacity } =
          getComputedStyle(node);
        const { width, height } = node.getBoundingClientRect();
        return {
          width,
          height,
          painted:
            visibility === "visible" &&
            Number(opacity) > 0 &&
            (backgroundImage !== "none" ||
              backgroundColor !== "rgba(0, 0, 0, 0)"),
        };
      }),
    );
  const positive = fills.filter(({ width, height }) => width > 0 && height > 0);
  expect(positive.length, kind).toBeGreaterThan(0);
  expect(
    positive.every((fill) => fill.painted),
    kind,
  ).toBe(true);
}

async function checkWidth(calc: Locator) {
  expect(
    await calc.evaluate((node) => {
      const doc = document.documentElement;
      return [
        doc,
        node,
        ...node.querySelectorAll("[data-v2-calculation-block]"),
      ]
        .filter((el) => el.scrollWidth > el.clientWidth + (el === doc ? 0 : 1))
        .map(
          (el) => el.getAttribute("data-v2-calculation-block") ?? el.tagName,
        );
    }),
  ).toEqual([]);
}

for (const theme of ["light", "dark"] as const) {
  test(`E29 S15: saved V3 renders seven populated calculation blocks (${theme})`, async ({
    page,
  }) => {
    const unexpected = await openSavedSelf(page, theme);
    await expect(page.locator("html")).toHaveClass(new RegExp(theme));
    await expect(page.locator('[data-v2-section-id="core"] h2')).toHaveText(
      "Ядро вашей личности",
    );
    const calc = page.locator(layer);
    await expect(calc).toHaveCount(1);
    await expect(calc).toContainText("Овен");
    expect(unexpected).toEqual([]);
    const names = [
      "key_indicators",
      "planet_positions",
      "balance_bars",
      "house_emphasis",
      "aspect_network",
      "key_aspects",
      "calculation_matrix",
    ];
    await expect(calc.locator("[data-v2-calculation-block]")).toHaveCount(
      names.length,
    );
    for (const name of names)
      await expect(calc.locator(block(name))).toBeVisible();
    const indicators = calc.locator(block("key_indicators"));
    await expect(indicators).toContainText("Овен");
    await expect(indicators).toContainText("Козерог");
    const positions = calc
      .locator(block("planet_positions"))
      .locator("tbody tr");
    const sun = positions.filter({
      has: page.locator("td:first-child", { hasText: "Солнце" }),
    });
    await expect(sun.locator("td").nth(1)).toHaveText("Овен");
    await expect(sun.locator("td").nth(2)).toHaveText("1");
    await expect(sun.locator("td").nth(3)).toHaveText(/12[.,]5(?:0)?°/);
    await expect(
      positions
        .filter({
          has: page.locator("td:first-child", { hasText: "Меркурий" }),
        })
        .locator("td")
        .nth(4),
    ).toHaveText(/R|да/i);
    const balances = calc.locator(block("balance_bars"));
    const fire = balances.locator("[data-balance-key]", { hasText: "Огонь" });
    await expect(fire.locator("[data-balance-value]")).toHaveText(/40\s*%/);
    const ratio = await fire
      .locator('[data-chart-fill="balance"]')
      .evaluate(
        (el) =>
          el.getBoundingClientRect().width / el.parentElement!.clientWidth,
      );
    expect(ratio).toBeCloseTo(0.4, 1);
    await checkFills(balances, "balance");
    const houses = calc.locator(block("house_emphasis"));
    await checkFills(houses, "house");
    const heights = await houses
      .locator("[data-house-fill]")
      .evaluateAll((nodes) =>
        Object.fromEntries(
          nodes.map((el) => [
            el.getAttribute("data-house-fill")!,
            el.getBoundingClientRect().height,
          ]),
        ),
      );
    expect(heights[1]).toBeGreaterThan(0);
    expect(heights[4] / heights[1]).toBeCloseTo(0.5, 1);
    expect(heights[2] ?? 0).toBe(0);
    const matrix = calc.locator(block("calculation_matrix"));
    // Matrix counts use the entire packet, not just the network sample.
    for (const [label, count] of [
      [/ресурс/i, "6"],
      [/напряжение/i, "3"],
    ] as const) {
      await expect(
        matrix
          .locator("div:has(> b + span)")
          .filter({ hasText: label })
          .locator(":scope > b"),
      ).toHaveText(count);
    }
    await checkFills(matrix, "matrix");
    const network = calc.locator(block("aspect_network"));
    const edges = network.locator("svg [data-aspect-edge]");
    const rows = calc
      .locator(block("key_aspects"))
      .locator("table")
      .first()
      .locator("[data-aspect-row]");
    await expect(edges).toHaveCount(8);
    await expect(rows).toHaveCount(8);
    await expect(calc.locator("[data-aspect-row]")).toHaveCount(9);
    expect(
      await edges.evaluateAll((nodes) =>
        nodes.map((el) => el.getAttribute("data-aspect-edge")).sort(),
      ),
    ).toEqual(
      await rows.evaluateAll((nodes) =>
        nodes.map((el) => el.getAttribute("data-aspect-row")).sort(),
      ),
    );
    for (const aspect of [/квадрат/i, /трин/i]) {
      await expect(rows.filter({ hasText: aspect }).first()).toBeVisible();
      const edge = network
        .getByRole("img", { name: aspect })
        .first()
        .locator("line");
      expect(
        await edge.evaluate(
          (el) =>
            (el as SVGLineElement).getTotalLength() > 0 &&
            getComputedStyle(el).stroke !== "none",
        ),
      ).toBe(true);
    }
    await expect(calc).not.toContainText(
      /\b(Sun|Moon|Mercury|Mars|Jupiter|Saturn|Uranus|Venus|Neptune|Pluto|Ascendant|Aries|Capricorn|Gemini|Pisces|Scorpio|Cancer|Leo|Sagittarius|fire|cardinal|square|trine|opposition|sextile|retrograde)\b/i,
    );
    await checkWidth(calc);
    expect(unexpected).toEqual([]);
  });
}

test("E29 S15: uncertain V3 preserves reliable facts and explains unavailable data", async ({
  page,
}) => {
  const unexpected = await openSavedSelf(page, "dark", true);
  const calc = page.locator(layer);
  await expect(calc).toHaveCount(1);
  await expect(calc).toContainText("Меркурий");
  const table = calc.locator(block("planet_positions"));
  await expect(table).toBeVisible();
  const mercury = table
    .locator("tbody tr")
    .filter({ has: page.locator("td:first-child", { hasText: "Меркурий" }) });
  await expect(mercury).toContainText("Овен");
  await expect(table.locator("tbody")).not.toContainText(/\d|°/);
  await expect(
    mercury.getByRole("cell", { name: /^(R|да|нет|прямое)$/i }),
  ).toHaveCount(0);
  await expect(calc.locator("[data-aspect-edge]")).toHaveCount(1);
  await expect(calc.locator("[data-aspect-edge]")).not.toHaveAttribute(
    "aria-label",
    /\d+ дом/,
  );
  await expect(
    calc
      .locator(`${block("key_indicators")} :is(b,div)`)
      .filter({ hasText: /°/ }),
  ).toHaveCount(0);

  await expect(calc.locator('[data-chart-fill="house"]:visible')).toHaveCount(
    0,
  );
  await checkFills(calc.locator(block("balance_bars")), "balance");
  await expect(
    calc.locator("[data-aspect-row]").filter({ hasText: /трин/i }),
  ).toBeVisible();
  const limits = calc
    .locator("details:not([open])")
    .filter({ hasText: /недостаточно данных/i });
  if (await limits.count())
    await limits.first().locator("summary").first().click();
  const mercuryFacts = calc.locator("dl > div").filter({ hasText: "Меркурий" });
  await expect(
    mercuryFacts.filter({ hasText: /Ретроградность: (да|нет)/i }),
  ).toHaveCount(0);
  for (const field of ["Дом", "Ретроградность", "Градус в знаке"]) {
    await expect(
      mercuryFacts
        .filter({ hasText: new RegExp(`${field}: недостаточно данных`, "i") })
        .first(),
    ).toBeVisible();
  }
  await expect(calc).not.toContainText(
    /\d+\s*дом(?:\s|$)|Дом:\s*\d|\d+:\d\d|Ретроградность: да|\b(Mercury|house|retrograde|sign_degree)\b/i,
  );
  await checkWidth(calc);
  expect(unexpected).toEqual([]);
});
