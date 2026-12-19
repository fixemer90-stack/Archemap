import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import type { AdminBusinessOverview } from "../../src/lib/api/admin-business";
import {
  incompleteWindowOverview,
  observedOverview,
  staleOverview,
  unavailableOverview,
  unknownReceiptsOverview,
} from "./support/admin-business-fixtures";
import { expect, test } from "./support/test";

const pagePath = "/admin/business";
const overviewPath = "/api/v1/admin/business/overview";
const tarotPath = "/api/v1/admin/business/tarot-health";
const tarotSnapshot = {
  as_of: observedOverview.as_of,
  daily_created: 3,
  question_created: 0,
  ready_attempts: 2,
  failed_attempts: 1,
  unknown_outcomes: 1,
  queued: 4,
  overdue_queued: 2,
  running: 0,
  expired_leases: 0,
};

const metric = (page: Page, label: string) =>
  page.getByText(label, { exact: true }).locator("..").locator("dd");

const widthMatrix = [320, 820, 1440];

for (const width of widthMatrix) {
  test(`tarot monitoring distinguishes observed zero from unavailable at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route(`**${overviewPath}`, (route) =>
      route.fulfill({ json: observedOverview }),
    );
    let reads = 0;
    await page.route(`**${tarotPath}`, (route) => {
      reads++;
      if (reads > 1) return route.fulfill({ status: 503, json: {} });
      return route.fulfill({ json: tarotSnapshot });
    });
    await page.goto(pagePath);
    await expect(metric(page, "Карты дня за 24 ч")).toHaveText("3");
    await expect(metric(page, "Расклады на вопрос за 24 ч")).toHaveText("0");
    await expect(metric(page, "Из них ожидают больше 5 минут")).toHaveText("2");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    await page.getByRole("button", { name: "Обновить данные" }).click();
    await expect(
      page.getByText("Мониторинг Нейротаро недоступен."),
    ).toBeVisible();
    await expect(metric(page, "Карты дня за 24 ч")).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: "Платежи и возвраты" }),
    ).toBeVisible();
    expect(reads).toBe(2);
  });
}

const productOverview = {
  ...observedOverview,
  accounts_created: 31,
  product_funnel: {
    unique_visitors: 1280,
    visitor_unit: "browser",
    registrations: 23,
    charts_created: 19,
    reports_ready: 7,
    reports_opened: 4,
    report_interactions: 11,
  },
} satisfies AdminBusinessOverview;

const productMetrics = [
  "Уникальные браузеры",
  "Успешные регистрации",
  "Созданные натальные карты",
  "Полностью сформированные отчёты",
  "Первые открытия отчётов",
  "Действия в отчётах",
];

test("business overview filters by Moscow calendar dates and refreshes the same window", async ({
  page,
}) => {
  const queries: string[] = [];
  await page.route(/\/api\/v1\/admin\/business\/overview(?:\?|$)/, (route) => {
    const url = new URL(route.request().url());
    queries.push(url.search);
    const landing = {
      through_date: "2026-11-20",
      observed: url.search ? 2 : 30,
    };
    return route.fulfill({
      json: url.search
        ? {
            ...productOverview,
            landing_documents: landing,
            product_funnel: {
              ...productOverview.product_funnel,
              registrations: 0,
              unique_visitors: 1,
            },
          }
        : { ...productOverview, landing_documents: landing },
    });
  });
  await page.goto(pagePath);
  await expect(metric(page, "Уникальные браузеры")).toHaveText(/1\s280/);
  await expect(page.getByText("Всё время", { exact: true })).toBeVisible();
  await expect(metric(page, "Учтённые загрузки")).toHaveText("30");
  await page.getByLabel("С даты", { exact: true }).fill("2026-11-20");
  await page
    .getByLabel("По дату включительно", { exact: true })
    .fill("2026-11-19");
  await page.getByRole("button", { name: "Показать период" }).click();
  await expect(
    page
      .getByRole("form", { name: "Выбор периода по Москве" })
      .getByRole("alert"),
  ).toContainText("корректный диапазон дат");
  expect(queries).toEqual([""]);
  await page
    .getByLabel("По дату включительно", { exact: true })
    .fill("2026-11-20");
  await page.getByRole("button", { name: "Показать период" }).click();
  await expect(metric(page, "Успешные регистрации")).toHaveText("0");
  await expect(metric(page, "Уникальные браузеры")).toHaveText("1");
  await expect(metric(page, "Учтённые загрузки")).toHaveText("2");
  const filter =
    "?from_date=2026-11-20&to_date=2026-11-21&timezone=Europe%2FMoscow";
  expect(queries).toEqual(["", filter]);
  await page.getByRole("button", { name: "Обновить данные" }).click();
  await expect(metric(page, "Успешные регистрации")).toHaveText("0");
  await expect(metric(page, "Уникальные браузеры")).toHaveText("1");
  await expect(metric(page, "Учтённые загрузки")).toHaveText("2");
  expect(queries).toEqual(["", filter, filter]);
  await page.getByRole("button", { name: "Всё время" }).click();
  await expect(metric(page, "Уникальные браузеры")).toHaveText(/1\s280/);
  expect(queries).toEqual(["", filter, filter, ""]);
});

test("product funnel shows independent totals with separate report opens and interactions", async ({
  page,
}) => {
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({ json: productOverview }),
  );
  await page.goto(pagePath);
  const funnel = page.locator("section").filter({
    has: page.getByRole("heading", {
      name: "Продуктовая воронка",
      exact: true,
    }),
  });
  await expect(funnel.locator("dt")).toHaveText(productMetrics);
  await expect(funnel.locator("dd")).toHaveText([
    /1\s280/,
    "23",
    "19",
    "7",
    "4",
    "11",
  ]);
  await expect(funnel.getByText(/не число людей/i)).toBeVisible();
  await expect(
    funnel.getByText(/за всё время или по выбранным датам/i),
  ).toBeVisible();
  await expect(funnel.locator("dd").filter({ hasText: /%/ })).toHaveCount(0);
  await expect(metric(page, "Создано аккаунтов")).toHaveText("31");
  await expect(metric(page, "По email")).toHaveText("16");
  await expect(metric(page, "Учтённые загрузки")).toHaveText(/1\s234/);
  await expect(metric(page, "Доля активации")).toHaveText(/37,5\s*%/);
  await expect(metric(page, "Готовые отчёты")).toHaveText("8");
});

test("product funnel distinguishes an older response, missing fields, nulls and zero", async ({
  page,
}) => {
  let payload: object = observedOverview;
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({ json: payload }),
  );
  const heading = page.getByRole("heading", { name: "Продуктовая воронка" });
  const funnel = page.locator("section").filter({ has: heading });

  await page.goto(pagePath);
  await expect(metric(page, "По email")).toHaveText("16");
  await expect(heading).toHaveCount(0);

  payload = {
    ...observedOverview,
    product_funnel: {
      unique_visitors: null,
      visitor_unit: null,
      registrations: 0,
      charts_created: null,
      reports_ready: 0,
      reports_opened: null,
    },
  };
  await page.reload();
  await expect(funnel.locator("dd")).toHaveText([
    "Нет данных",
    "0",
    "Нет данных",
    "0",
    "Нет данных",
    "Не передано",
  ]);

  payload = {
    ...observedOverview,
    product_funnel: {
      unique_visitors: 0,
      registrations: null,
      charts_created: 0,
      reports_ready: null,
      reports_opened: 0,
      report_interactions: 0,
    },
  };
  await page.reload();
  await expect(funnel.locator("dd")).toHaveText([
    "0",
    "Нет данных",
    "0",
    "Нет данных",
    "0",
    "0",
  ]);
});

test("account totals stay independent of event coverage and landing observations", async ({
  page,
}, info) => {
  const currentOverview = {
    ...unavailableOverview,
    landing_documents: observedOverview.landing_documents,
    accounts_created: 8,
  };
  let payload: object = currentOverview;
  await page.route(`**${overviewPath}`, (route) => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: payload });
  });

  await page.goto(pagePath);
  const accounts = metric(page, "Создано аккаунтов");
  await expect(accounts).toHaveText("8");
  await expect(
    page.getByText(/по базе аккаунтов.*удалённые не учитываются/i),
  ).toBeVisible();
  await expect(metric(page, "Учтённые загрузки")).toHaveText(/1\s234/);
  for (const label of [
    "По email",
    "Через внешний аккаунт",
    "Способ неизвестен",
    "Подтверждения email",
  ]) {
    await expect(metric(page, label)).toHaveText("Нет данных");
  }
  await page.setViewportSize({ width: 320, height: 920 });
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
  await accounts.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("accounts-created-320.png") });

  payload = { ...currentOverview, accounts_created: 0 };
  await page.reload();
  await expect(accounts).toHaveText("0");

  payload = { ...currentOverview, accounts_created: null };
  await page.reload();
  await expect(accounts).toHaveText("Нет данных");

  payload = observedOverview;
  await page.reload();
  await expect(accounts).toHaveText("Нет данных");
  await expect(metric(page, "По email")).toHaveText("16");
});

test("landing documents show observations separately, never an inferred zero", async ({
  page,
}) => {
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({
      json: {
        ...observedOverview,
        landing_documents: { through_date: "2026-11-22", observed: 1234 },
      },
    }),
  );
  await page.goto(pagePath);
  const landing = page.locator("section").filter({
    has: page.getByRole("heading", { name: "Загрузки главной", exact: true }),
  });
  await expect(landing.getByText(/покрытие не подтверждено/i)).toBeVisible();
  await expect(metric(page, "Учтённые загрузки")).toHaveText(/1\s234/);
  await expect(metric(page, "По email")).toHaveText("16");

  await page.unroute(`**${overviewPath}`);
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({
      json: {
        ...observedOverview,
        landing_documents: { through_date: "2026-11-22", observed: null },
      },
    }),
  );
  await page.reload();
  await expect(metric(page, "Учтённые загрузки")).toHaveText("Нет данных");
});

test("report KPIs describe generation, not delivery or reading", async ({
  page,
}) => {
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({ json: observedOverview }),
  );
  await page.goto(pagePath);

  await expect(page.getByText(/доставка отч[её]тов/i)).toHaveCount(0);
  await expect(
    page.getByText("Регистрации, активация, платежи и формирование отчётов."),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Формирование отчётов", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Запросы и результаты учитываются по дате каждого события. Доставка и прочтение отчётов не отслеживаются в этом обзоре.",
    ),
  ).toBeVisible();
  await expect(metric(page, "Принятые запросы")).toHaveText("12");
  await expect(metric(page, "Готовые отчёты")).toHaveText("8");
  await expect(metric(page, "Частично готовые отчёты")).toHaveText("3");
  await expect(metric(page, "Ошибки формирования")).toHaveText("1");
});

for (const theme of ["light", "dark"] as const) {
  test(`observed amounts and responsive layout (${theme})`, async ({
    page,
  }, info) => {
    test.skip(
      info.project.name === "chromium-mobile",
      "desktop project runs the complete viewport matrix",
    );
    await page.addInitScript((storedTheme) => {
      localStorage.setItem("astrotype-theme", storedTheme);
    }, theme);
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      expect(request.method()).toBe("GET");
      const path = new URL(request.url()).pathname;
      expect([overviewPath, tarotPath]).toContain(path);
      await route.fulfill({
        json: path === tarotPath ? tarotSnapshot : productOverview,
      });
    });
    await page.goto(pagePath);
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${theme}\\b`),
    );
    await expect(
      page.getByText("Данные наблюдаются", { exact: true }),
    ).toBeVisible();
    await expect(metric(page, "Первые открытия отчётов")).toHaveText("4");
    await expect(metric(page, "Карты дня за 24 ч")).toHaveText("3");
    await expect(metric(page, "Доля активации")).toHaveText(/37,5\s*%/);
    await expect(metric(page, "Способ неизвестен")).toHaveText("0");
    await expect(metric(page, "Тестовые платежи")).toHaveText("2");
    await expect(metric(page, "Начатые оплаты")).toHaveText("13");
    await expect(metric(page, "Ожидают завершения")).toHaveText("4");
    await expect(metric(page, "Не завершились оплатой")).toHaveText("3");
    await expect(metric(page, "Оплата подтверждена")).toHaveText("5");
    await expect(metric(page, "Исход неизвестен")).toHaveText("1");
    await expect(metric(page, "Режим неизвестен")).toHaveText("0");
    await expect(metric(page, "Получено").getByRole("listitem")).toHaveText([
      "9007199254740993.01 RUB",
      "59.20 USD",
    ]);
    await expect(metric(page, "Подтверждённые возвраты")).toHaveText(
      "Нет данных",
    );
    await expect(metric(page, "Активные платные доступы")).toHaveText("3");
    await expect(metric(page, "Подтверждённый минимум")).toHaveCount(0);
    await expect(
      metric(page, "Ежемесячная регулярная выручка (MRR)"),
    ).toHaveText("Не подтверждена");
    await expect(metric(page, "Период · Europe/Moscow")).toHaveText(
      "Всё время",
    );
    for (const width of widthMatrix) {
      await page.setViewportSize({ width, height: 920 });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBeLessThanOrEqual(width);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
      await page.screenshot({
        fullPage: true,
        path: info.outputPath(`observed-${theme}-${width}.png`),
      });
    }
  });

  test(`unavailable overview is keyboard-retryable (${theme})`, async ({
    page,
  }) => {
    await page.addInitScript((storedTheme) => {
      localStorage.setItem("astrotype-theme", storedTheme);
    }, theme);
    const requests: string[] = [];
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      requests.push(`${request.method()} ${path}`);
      if (path === "/api/v1/users/me") {
        await route.fulfill({
          json: {
            id: "operator-fixture",
            name: "Оператор",
            email: "operator@example.com",
            is_active: true,
          },
        });
        return;
      }
      await route.fulfill({
        status: 503,
        json: { detail: "internal diagnostic" },
      });
    });
    await page.goto(pagePath);
    await expect(
      page.getByRole("heading", { name: "Бизнес-обзор" }),
    ).toBeVisible();
    await expect(page.getByRole("main").getByRole("alert")).toContainText(
      "Данные недоступны",
    );
    await expect(page.getByText("internal diagnostic")).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: "Платежи и возвраты" }),
    ).toHaveCount(0);
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${theme}\\b`),
    );

    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("link", { name: "В личный кабинет" }),
    ).toBeFocused();
    await page.keyboard.press("Tab");
    const retry = page.getByRole("button", { name: "Повторить запрос" });
    await expect(retry).toBeFocused();
    expect(
      await retry.evaluate((element) => getComputedStyle(element).outlineStyle),
    ).not.toBe("none");
    await page.keyboard.press("Enter");
    await expect
      .poll(() => requests)
      .toEqual([`GET ${overviewPath}`, `GET ${overviewPath}`]);
    await expect(page.getByRole("main").getByRole("alert")).toContainText(
      "Данные недоступны",
    );
    await expect(retry).toBeFocused();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.keyboard.press("Shift+Tab");
    await expect(
      page.getByRole("link", { name: "В личный кабинет" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(
      page.getByRole("heading", { name: "Оператор, ваша карта рядом" }),
    ).toBeVisible();
  });
}

test("overview denial renders no aggregate or server diagnostic", async ({
  page,
}) => {
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({ status: 403, json: { detail: "internal diagnostic" } }),
  );
  await page.goto(pagePath);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Нет доступа",
  );
  await expect(page.getByText("internal diagnostic")).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Платежи и возвраты" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Повторить запрос" }),
  ).toHaveCount(0);
});

test("server coverage and cohort states stay distinct from observed zero", async ({
  page,
}) => {
  let release = () => {};
  const holdResponse = new Promise<void>((resolve) => {
    release = resolve;
  });
  let requests = 0;
  await page.route(`**${overviewPath}`, async (route) => {
    requests += 1;
    if (requests === 1) {
      await holdResponse;
      await route.fulfill({ json: staleOverview });
    } else {
      await route.fulfill({ json: unavailableOverview });
    }
  });
  await page.goto(pagePath);
  try {
    await expect(
      page
        .getByRole("status")
        .filter({ hasText: "Загружаем бизнес-показатели" }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Платежи и возвраты" }),
    ).toHaveCount(0);
  } finally {
    release();
  }
  await expect(
    page.getByText("Данные устарели", { exact: true }),
  ).toBeVisible();
  await expect(metric(page, "Доля активации")).toHaveText(
    "7 дней наблюдения ещё не прошли",
  );
  await expect(metric(page, "Реальные платежи")).toHaveText("0");
  await expect(metric(page, "Ожидают завершения")).toHaveText("0");
  await expect(metric(page, "Активные платные доступы")).toHaveText("0");
  await expect(metric(page, "Получено")).toHaveText("Нет реальных поступлений");

  await page.getByRole("button", { name: "Обновить данные" }).click();
  await expect(
    page.getByText("Покрытие недоступно", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/Покрытие периода неполное/)).toBeVisible();
  await expect(metric(page, "Доля активации")).toHaveText("Нет данных");
  await expect(metric(page, "Реальные платежи")).toHaveText("Нет данных");
  await expect(metric(page, "Ожидают завершения")).toHaveText("Нет данных");
  await expect(metric(page, "Не завершились оплатой")).toHaveText("Нет данных");
  await expect(metric(page, "Оплата подтверждена")).toHaveText("Нет данных");
  await expect(metric(page, "Исход неизвестен")).toHaveText("Нет данных");
  await expect(metric(page, "Получено")).toHaveText("Нет данных");
  await expect(metric(page, "Активные платные доступы")).toHaveText(
    "Нет данных",
  );
  await expect(metric(page, "Подтверждённый минимум")).toHaveCount(0);
  await expect(
    page.getByText("Оценочные затраты не входят в этот обзор."),
  ).toBeVisible();
});

for (const { title, overview, minimum, cashReason } of [
  {
    title: "unclassified receipts",
    overview: unknownReceiptsOverview,
    minimum: "3",
    cashReason: "Есть платежи с неизвестным режимом.",
  },
  {
    title: "an incomplete window",
    overview: incompleteWindowOverview,
    minimum: "0",
    cashReason: "Неполное покрытие периода.",
  },
]) {
  test(`cash is unavailable for ${title} and partial Plus shows only a lower bound`, async ({
    page,
  }) => {
    await page.route(`**${overviewPath}`, (route) =>
      route.fulfill({ json: overview }),
    );
    await page.goto(pagePath);
    await expect(metric(page, "Получено")).toHaveText(
      `Нет данных ${cashReason}`,
    );
    await expect(metric(page, "Получено").getByRole("listitem")).toHaveCount(0);
    await expect(metric(page, "Реальные платежи")).toHaveText("4");
    await expect(metric(page, "Режим неизвестен")).toHaveText(
      String(overview.payments.unknown),
    );
    await expect(metric(page, "Активные платные доступы")).toHaveText(
      "Нет данных",
    );
    await expect(metric(page, "Подтверждённый минимум")).toHaveText(minimum);
    await expect(
      page.getByText("Неполное покрытие платных периодов"),
    ).toBeVisible();
  });
}

test("malformed money is rejected rather than silently rounded or zero-filled", async ({
  page,
}) => {
  await page.route(`**${overviewPath}`, (route) =>
    route.fulfill({
      json: {
        ...observedOverview,
        live_cash_received: [{ currency: "RUB", amount: 123.45 }],
      },
    }),
  );
  await page.goto(pagePath);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Данные недоступны",
  );
  await expect(
    page.getByRole("heading", { name: "Платежи и возвраты" }),
  ).toHaveCount(0);
});

test("missing session offers sign-in without rendering the overview", async ({
  page,
}) => {
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    expect(`${request.method()} ${path}`).toMatch(
      /^(GET \/api\/v1\/admin\/business\/overview|POST \/api\/v1\/auth\/refresh)$/,
    );
    await route.fulfill({
      status: 401,
      json: { detail: "unauthenticated fixture" },
    });
  });
  await page.goto(pagePath);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Войдите, чтобы открыть бизнес-обзор",
  );
  await expect(page.getByRole("link", { name: "Войти" })).toHaveAttribute(
    "href",
    "/login?next=%2Fadmin%2Fbusiness",
  );
  await expect(
    page.getByRole("heading", { name: "Платежи и возвраты" }),
  ).toHaveCount(0);
});
