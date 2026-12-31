import {
  mockThemeMatrixApi,
  v2ReadyReport,
  setStoredTheme,
} from "./support/mock-theme";
import { expect, test } from "./support/test";

const legacyOrder = [
  "growth_vector",
  "core_pattern",
  "perception_and_mind",
  "emotional_regulation",
  "agency_and_desire",
  "relationships_and_intimacy",
];
const legacy = {
  ...v2ReadyReport,
  report: {
    ...v2ReadyReport.report,
    narrative_payload: {
      section_order: legacyOrder,
      sections: legacyOrder
        .map((section_id, i) => ({
          section_id,
          title: `Глава ${i + 1}`,
          body: `Текст главы ${i + 1}.`,
        }))
        .reverse(),
    },
  },
};
const sections = [
  ["core", "Ядро вашей личности"],
  // A saved order distinct from the current registry must survive reading.
  ["perception", "Как вы воспринимаете мир и мыслите"],
  ["impression", "Каким вас видят и какой вы внутри"],
  ["emotions", "Ваши эмоции и переживания"],
  ["desires", "Чего вы на самом деле хотите"],
  ["action", "Как вы принимаете решения и действуете"],
  ["closeness", "Близость, доверие и уязвимость"],
  ["conflict", "Ваши внутренние противоречия"],
  ["blindspots", "Что вы можете не замечать в себе"],
  ["potential", "Ваши сильные стороны и нереализованный потенциал"],
].map(([key, title]) => ({
  key,
  title,
  body: `${title}. Пример из повседневной жизни.`,
}));
const current = {
  report: {
    id: legacy.report.id,
    version: 1,
    narrative_version: "self_v3",
    status: "complete",
    deterministic_payload: { facts: [], limitations: [] },
    missing_sections: [],
    narrative_payload: { sections },
  },
  progress: {
    narrative_version: "self_v3",
    generation_id: "generation-1",
    report_id: legacy.report.id,
    status: "complete",
    ready_segments: 10,
    total_segments: 10,
    failed_segments: 0,
    can_retry: false,
    error_code: null,
  },
};
test("E30: основание у выбранного наблюдения", async ({ page }) => {
  await mockThemeMatrixApi(page);
  const basis =
    "«Пример из повседневной жизни.»\nЛуна · Знак: Лев\nЛуна · Дом: недостаточно данных для точного расчёта\nВ этом прочтении знак не определяет характер.";
  const saved = sections.map((s, i) => ({
    ...s,
    basis: i === 0 ? basis : i === 1 ? " " : undefined,
  }));
  await page.route(
    `**/api/v1/astrotype-v2/reports/${legacy.report.id}`,
    (route) =>
      route.fulfill({
        json: {
          ...current,
          report: { ...current.report, narrative_payload: { sections: saved } },
        },
      }),
  );
  await page.goto("/report/v2/profile-1");
  const toggle = page.getByText("На чём основана интерпретация", {
    exact: true,
  });
  await expect(toggle).toHaveCount(1);
  const section = page.locator('[data-v2-section-id="core"]');
  const content = section.locator("[data-self-basis]");
  await expect(content).toBeHidden();
  const calls: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/api/") && req.method() !== "GET")
      calls.push(req.method());
  });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(content).toBeVisible();
  expect(await content.textContent()).toBe(basis);
  await expect(section.locator("p").first()).toHaveText(sections[0].body);
  for (const width of [page.viewportSize()!.width, 820, 320]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await content.evaluate(
        (el) =>
          el.scrollWidth <= el.clientWidth &&
          document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect((await toggle.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  await toggle.click();
  await expect(content).toBeHidden();
  expect(calls).toEqual([]);
});

for (const [name, response, titles] of [
  ["V2", legacy, legacyOrder.map((_, i) => `Глава ${i + 1}`)],
  ["V3", current, sections.map((s) => s.title)],
  [
    "unknown",
    {
      ...legacy,
      report: { ...legacy.report, narrative_version: "self_future" },
    },
    [],
  ],
] as const) {
  test(`e29_10_01: ${name}`, async ({ page }) => {
    await mockThemeMatrixApi(page);
    await page.route(
      `**/api/v1/astrotype-v2/reports/${legacy.report.id}`,
      (route) => route.fulfill({ json: response }),
    );
    await page.goto("/report/v2/profile-1");
    await expect(page.locator('[data-v2-reader="canonical"]')).toBeVisible();
    const headings = page.locator("[data-v2-section-id] h2:visible");
    await expect(headings).toHaveText([...titles]);
    if (name === "unknown") {
      await expect(
        page.getByText("Эту версию отчёта", { exact: false }),
      ).toBeVisible();
      await expect(page.getByText("Текст главы 1.")).toHaveCount(0);
    }
    if (name === "V3") {
      await expect(page.locator("[data-v2-section-id] p")).toHaveText(
        sections.map((s) => s.body),
      );
      expect(
        await page
          .locator("[data-v2-section-id]")
          .evaluateAll((nodes) =>
            nodes.map((node) => node.getAttribute("data-v2-section-id")),
          ),
      ).toEqual(sections.map((s) => s.key));
    }
  });
}

test("e29_10_02: reload before report ID resumes the same job and stops at publication", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000029";
  const report_id = "00000000-0000-4000-8000-000000000030";
  const job = `${api}/generations/${generation_id}`;
  const report = `${api}/${report_id}`;
  const requests: string[] = [];
  let reloaded = false;
  await page.route(`**${api}**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    requests.push(`${req.method()} ${path}`);
    if (path === api)
      return route.fulfill({
        status: 202,
        json: {
          contract_version: "astrotype_v2_generation_job_v1",
          status: "queued",
          profile_id: "profile-1",
          generation_id,
        },
      });
    const progress = { ...current.progress, generation_id, report_id };
    if (path === job) {
      if (!reloaded) return route.abort("connectionreset");
      return route.fulfill({
        json: {
          ...progress,
          links: { report, progress: `${report}/progress` },
        },
      });
    }
    if (path === report)
      return route.fulfill({
        json: { report: { ...current.report, id: report_id }, progress },
      });
    return route.abort();
  });
  await page.goto("/report/v2/profile-1");
  await expect.poll(() => requests).toEqual([`POST ${api}`, `GET ${job}`]);
  reloaded = true;
  await page.reload();
  await expect(page.locator("[data-v2-section-id] h2:visible")).toHaveText(
    sections.map((s) => s.title),
  );
  expect(
    await page.evaluate(() => Object.values(sessionStorage)),
  ).not.toContain(generation_id);
  // Wait beyond the five-second polling interval to catch a leftover timer.
  await page.waitForTimeout(5500);
  expect(requests).toEqual([
    `POST ${api}`,
    `GET ${job}`,
    `GET ${job}`,
    `GET ${report}`,
  ]);
});

test("e29_10_02: a removed job stops observation without a replacement order", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000031";
  const methods: string[] = [];
  await page.route(`**${api}`, (route) => {
    methods.push(route.request().method());
    return route.fulfill({
      status: 202,
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "queued",
        profile_id: "profile-1",
        generation_id,
      },
    });
  });
  await page.route(`**${api}/generations/${generation_id}`, (route) => {
    methods.push(route.request().method());
    return route.fulfill({
      status: 404,
      json: { detail: "Задание недоступно" },
    });
  });
  await page.goto("/report/v2/profile-1");
  await expect(page.getByText("Не удалось подготовить отчёт")).toBeVisible();
  expect(methods).toEqual(["POST", "GET"]);
  expect(
    await page.evaluate(() => Object.values(sessionStorage)),
  ).not.toContain(generation_id);
});

for (const anchoring of ["auto", "none"]) {
  test(`e29_10_03: calculation help stays in place with overflow-anchor ${anchoring}`, async ({
    page,
  }) => {
    await checkCalculationHelp(page, anchoring);
  });
}
async function checkCalculationHelp(
  page: import("@playwright/test").Page,
  anchoring: string,
) {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000033";
  const report_id = "00000000-0000-4000-8000-000000000034";
  const report = `${api}/${report_id}`;
  let published = false;
  const progress = () => ({
    ...current.progress,
    generation_id,
    report_id,
    ...(published
      ? {}
      : {
          status: "deterministic_ready",
          ready_segments: null,
          total_segments: null,
          failed_segments: null,
        }),
  });
  await page.route(`**${api}`, (route) =>
    route.fulfill({
      status: 202,
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "queued",
        profile_id: "profile-1",
        generation_id,
      },
    }),
  );
  await page.route(`**${api}/generations/${generation_id}`, (route) =>
    route.fulfill({
      json: {
        ...progress(),
        links: { report, progress: `${report}/progress` },
      },
    }),
  );
  await page.route(`**${report}`, (route) =>
    route.fulfill({
      json: {
        report: {
          ...current.report,
          id: report_id,
          status: progress().status,
          narrative_payload: published
            ? current.report.narrative_payload
            : null,
          deterministic_payload: {
            facts: [
              { body: "Sun", property: "sign", value: "Aries" },
              { body: "Sun", property: "sign_degree", value: 12.5 },
              { body: "Sun", property: "house", value: 4 },
              { body: "Sun", property: "retrograde", value: false },
              { body: "Moon", property: "sign", value: "Cancer" },
              {
                category: "element",
                group: "fire",
                share: 0.3,
                members: ["Sun", "Mars", "Mercury"],
                population: [
                  "Sun",
                  "Moon",
                  "Mercury",
                  "Venus",
                  "Mars",
                  "Jupiter",
                  "Saturn",
                  "Uranus",
                  "Neptune",
                  "Pluto",
                ],
                emphasis: null,
              },
              {
                participants: ["Sun", "Moon"],
                aspect: "square",
                orb: 1,
                limit: 7,
                applying: null,
              },
            ],
            limitations: [{ body: "Moon", unavailable: "house" }],
          },
        },
        progress: progress(),
      },
    }),
  );
  await page.setViewportSize({
    width: page.viewportSize()!.width,
    height: 480,
  });
  await page.goto("/report/v2/profile-1");
  await page.addStyleTag({
    content: `html,body {overflow-anchor:${anchoring};scroll-behavior:auto!important}`,
  });
  const calc = page.locator("#self-calculation");
  await expect(calc).toContainText("Овен");
  await expect(calc).toContainText("Рак");
  await expect(calc).toContainText("12,5°");
  const sun = calc
    .locator('[data-v2-calculation-block="planet_positions"] tbody tr')
    .filter({ hasText: "Солнце" })
    .first()
    .locator("td");
  await expect(sun.nth(2)).toHaveText("4");
  await expect(sun.nth(4)).toHaveText("нет");
  await expect(calc).toContainText("Огонь");
  await expect(calc).toContainText("30 %");
  await expect(calc).toContainText("Дом: недостаточно данных");
  await expect(calc).toContainText(/квадрат/i);
  await expect(calc).not.toContainText(/Moon|Sun|house|square/);
  await expect(page.locator("[data-v2-section-id]")).toHaveCount(0);
  const trigger = calc
    .getByRole("button", { name: "Пояснить термин: Знак", exact: true })
    .first();
  await trigger.evaluate((el) => el.scrollIntoView({ block: "center" }));
  await trigger.click();
  const close = page
    .getByRole("dialog")
    .getByRole("button", { name: "Закрыть" });
  await expect(close).toBeFocused();
  const top = () => trigger.evaluate((el) => el.getBoundingClientRect().top);
  const before = await top();
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  published = true;
  await expect(
    page.locator('[data-v2-reader-block="narrative"] [role="status"]'),
  ).toHaveText("Текст отчёта готов", { timeout: 15000 });
  await expect(close).toBeFocused();
  await close.click();
  await expect(
    page.getByText("Текст отчёта готов", { exact: true }),
  ).toBeInViewport();
  await expect(trigger).toBeFocused();
  await expect(trigger).toBeInViewport();
  expect(Math.abs((await top()) - before)).toBeLessThan(3);
  await expect(page.locator("[data-v2-section-id] h2")).toHaveText(
    sections.map((s) => s.title),
  );
}

for (const mode of [
  "allowed",
  "blocked",
  "offline",
  "lost",
  "conflict",
  "active",
  "mismatch",
]) {
  test(`e29_10_04: ${mode}`, async ({ page }) => {
    await mockThemeMatrixApi(page);
    const api = "/api/v1/astrotype-v2/reports";
    const generation_id = "00000000-0000-4000-8000-000000000041";
    const report_id = "00000000-0000-4000-8000-000000000042";
    const report = `${api}/${report_id}`;
    const job = `${api}/generations/${generation_id}`;
    const calls: string[] = [];
    const commands: { key: string; body: unknown }[] = [];
    let active = false;
    let offline = mode === "offline";
    let complete = false;
    const progress = () => ({
      ...current.progress,
      generation_id,
      report_id,
      ...(complete
        ? {}
        : {
            status: "partial",
            ready_segments: 9,
            failed_segments: 1,
            can_retry: mode !== "blocked",
            ...(active
              ? {
                  status: "narrative_generating",
                  failed_segments: 0,
                  can_retry: false,
                }
              : {}),
            error_code: "chapter_unavailable",
          }),
    });
    await page.route(`**${api}**`, async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      calls.push(`${req.method()} ${path}`);
      if (path === api)
        return route.fulfill({
          status: 202,
          json: {
            contract_version: "astrotype_v2_generation_job_v1",
            status: "queued",
            profile_id: "profile-1",
            generation_id,
          },
        });
      if (path === job) {
        if (offline) return route.abort("connectionreset");
        return route.fulfill({
          json: {
            ...progress(),
            links: { report, progress: `${report}/progress` },
          },
        });
      }
      if (path === report)
        return route.fulfill({
          json: {
            progress: {
              ...progress(),
              ...(mode === "mismatch" ? { generation_id: report_id } : {}),
            },
            report: {
              ...current.report,
              id: report_id,
              status: progress().status,
              ...(complete
                ? {}
                : {
                    narrative_payload: { sections: sections.slice(0, 9) },
                    ...(active ? { narrative_payload: null } : {}),
                    missing_sections: [
                      { key: sections[9].key, title: sections[9].title },
                    ],
                  }),
            },
          },
        });
      if (path === `${report}/regenerate`) {
        commands.push({
          key: req.headers()["idempotency-key"],
          body: req.postDataJSON(),
        });
        if (mode === "lost" && commands.length === 1)
          return route.abort("connectionreset");
        active = mode === "active";
        complete = !active;
        if (mode === "conflict")
          return route.fulfill({
            status: 409,
            json: { detail: "Retry not available" },
          });
        return route.fulfill({
          status: 202,
          json: {
            generation_id,
            report_id,
            status: "queued",
            narrative_version: "self_v3",
            retry_id: "00000000-0000-4000-8000-000000000043",
          },
        });
      }
      return route.abort();
    });
    await page.goto("/report/v2/profile-1");
    const refresh = page.getByRole("button", { name: "Обновить статус" });
    const retry = page.getByRole("button", {
      name: "Подготовить недостающую главу",
    });
    const headings = page.locator("[data-v2-section-id] h2");
    if (offline) {
      await expect(refresh).toBeVisible();
      offline = false;
      await refresh.click();
    }
    await expect(headings).toHaveCount(9);
    expect(calls).toEqual([
      `POST ${api}`,
      `GET ${job}`,
      ...(mode === "offline" ? [`GET ${job}`] : []),
      `GET ${report}`,
    ]);
    if (mode === "blocked" || mode === "mismatch") {
      await expect(retry).toHaveCount(0);
      return;
    }
    await expect(retry).toBeVisible();
    if (mode === "offline") return;
    await retry.evaluate((el: HTMLElement) => {
      el.click();
      el.click();
    });
    if (mode === "active") {
      await expect(
        page.locator('[data-self-narrative-status="loading"]'),
      ).toBeVisible();
      await expect(retry).toHaveCount(0);
      active = false;
      complete = true;
    }
    if (mode === "lost") {
      await expect(refresh).toBeVisible();
      await expect(retry).toHaveCount(0);
      await expect(headings).toHaveCount(9);
      await page.reload();
      await expect(retry).toBeVisible();
      expect(commands).toHaveLength(1);
      await retry.click();
    }
    await expect(headings).toHaveCount(10, { timeout: 15000 });
    await expect(retry).toHaveCount(0);
    expect(commands).toHaveLength(mode === "lost" ? 2 : 1);
    expect(commands[0].key).toMatch(
      /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/,
    );
    expect(commands[0].body).toEqual({ scope: "failed_only", generation_id });
    if (mode === "lost") expect(commands[1]).toEqual(commands[0]);
    expect(calls.filter((x) => x === `POST ${api}`)).toHaveLength(1);
    expect(calls.slice(-2)).toEqual([`GET ${job}`, `GET ${report}`]);
  });
}

for (const destination of ["profile", "logout"]) {
  for (const delayed of ["status", "detail"])
    test(`e29_10_05: delayed ${delayed} after ${destination}`, async ({
      page,
    }) => {
      const expected =
        delayed === "status"
          ? ["order", "status"]
          : ["order", "status", "detail"];
      await mockThemeMatrixApi(page);
      const api = "/api/v1/astrotype-v2/reports";
      const old = "profile-old";
      const job = "00000000-0000-4000-8000-000000000051";
      const id = "00000000-0000-4000-8000-000000000052";
      let release!: () => void;
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      const calls: string[] = [];
      await page.route(`**${api}**`, async (route) => {
        const req = route.request();
        const path = new URL(req.url()).pathname;
        if (path === api && req.postDataJSON().profile_id === old) {
          calls.push("order");
          return route.fulfill({
            status: 202,
            json: {
              contract_version: "astrotype_v2_generation_job_v1",
              status: "queued",
              generation_id: job,
              profile_id: old,
            },
          });
        }
        const progress = {
          ...current.progress,
          generation_id: job,
          report_id: id,
          status: "narrative_generating",
        };
        if (path === `${api}/generations/${job}`) {
          calls.push("status");
          if (delayed === "status") await gate;
          return route.fulfill({
            json: {
              ...progress,
              links: {
                report: `${api}/${id}`,
                progress: `${api}/${id}/progress`,
              },
            },
          });
        }
        if (path === `${api}/${id}`) {
          calls.push("detail");
          if (delayed === "detail") await gate;
          return route.fulfill({
            json: {
              report: {
                ...current.report,
                id,
                status: progress.status,
                narrative_payload: {
                  sections: [
                    {
                      key: "core",
                      title: "Прежний профиль",
                      body: "Чужой текст",
                    },
                  ],
                },
              },
              progress,
            },
          });
        }
        return route.fallback();
      });
      await page.goto(`/report/v2/${old}`);
      await expect.poll(() => calls).toEqual(expected);
      await page.evaluate(() => {
        document.documentElement.dataset.sessionProbe = "clean";
        new MutationObserver(() => {
          if (document.body.innerText.includes("Чужой текст"))
            document.documentElement.dataset.sessionProbe = "leak";
        }).observe(document.body, {
          subtree: true,
          childList: true,
          characterData: true,
        });
      });
      await page.getByRole("link", { name: "В кабинет" }).click();
      await expect(page).toHaveURL(/\/dashboard$/);
      if (destination === "profile") {
        await page.locator('a[href="/report/v2/profile-1"]').first().click();
        await expect(
          page.locator("[data-v2-section-id] h2").first(),
        ).toBeVisible();
      } else {
        await page.route("**/api/v1/auth/logout", (route) =>
          route.fulfill({ status: 204 }),
        );
        const menu = page.getByRole("button", { name: "Открыть меню" });
        if (await menu.isVisible()) await menu.click();
        await page.getByRole("button", { name: "Выйти", exact: true }).click();
        await expect(page).toHaveURL(/\/login/);
        await page.route("**/api/v1/users/me", (route) =>
          route.fulfill({ status: 401 }),
        );
        await page.route("**/api/v1/auth/refresh", (route) =>
          route.fulfill({ status: 401 }),
        );
      }
      release();
      await page.evaluate(
        () =>
          new Promise<void>((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
          ),
      );
      if (destination === "profile")
        await expect(
          page.locator("[data-v2-section-id] h2").first(),
        ).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(
        destination === "profile" ? /\/dashboard$/ : /\/login/,
      );
      await page.waitForTimeout(5500);
      expect(calls).toEqual(expected);
      await expect(page.locator("html")).toHaveAttribute(
        "data-session-probe",
        "clean",
      );
      await expect(page.getByText("Чужой текст")).toHaveCount(0);
    });
}

test("e29_10_06: keyboard reaches potential and returns from help above the bottom bar", async ({
  page,
}) => {
  await page.setViewportSize({
    width: page.viewportSize()!.width,
    height: 480,
  });
  await mockThemeMatrixApi(page);
  const response = structuredClone(current);
  response.report.narrative_payload.sections[9].body = [
    "Вы умеете замечать возможности, которые другие пропускают. ".repeat(18),
    "Асцендент помогает понять, как вы проявляете эту силу.",
  ].join("\n\n");
  await page.route(
    `**/api/v1/astrotype-v2/reports/${response.report.id}`,
    (route) => route.fulfill({ json: response }),
  );
  await page.goto("/report/v2/profile-1");
  const contents = page.getByRole("button", { name: /^Главы/ });
  await expect(page.locator("#self-section-potential")).toBeAttached();
  const tabTo = async (target: typeof contents) => {
    for (let i = 0; i < 60; i++) {
      await page.keyboard.press("Tab");
      if (await target.evaluate((node) => node === document.activeElement))
        return;
    }
    await expect(target).toBeFocused();
  };
  if (
    !(await page
      .getByRole("navigation", { name: "Разделы отчёта" })
      .isVisible())
  ) {
    await tabTo(contents);
    await page.keyboard.press("Enter");
  }
  const link = page
    .getByRole("navigation", { name: "Разделы отчёта" })
    .getByRole("link", { name: sections[9].title });
  await expect(link).toBeVisible();
  await tabTo(link);
  await page.keyboard.press("Enter");
  const chapter = page.locator("#self-section-potential");
  await expect(chapter).toBeFocused();
  const source = chapter.getByRole("button", {
    name: "Пояснить термин: Асцендент",
  });
  await page.keyboard.press("Tab");
  await expect(source).toBeFocused();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Закрыть" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(source).toBeFocused();
  await expect(source).toBeInViewport({ ratio: 1 });
  const last = chapter.locator("p").last();
  await expect(last).toHaveText(/эту силу\.$/);
  await expect
    .poll(() =>
      last.evaluate((p) => {
        const range = document.createRange();
        range.selectNodeContents(p);
        const line = Array.from(range.getClientRects()).at(-1)!;
        return (
          line.top >= 0 &&
          line.bottom <= innerHeight &&
          [line.left + 1, line.right - 1].every((x) =>
            p.contains(document.elementFromPoint(x, line.bottom - 1)),
          )
        );
      }),
    )
    .toBe(true);
});

test("e29_10_07: long Russian words, calculation rows, help and the historical table fit", async ({
  page,
  isMobile,
}, info) => {
  await mockThemeMatrixApi(page);
  let historical = false;
  const response = {
    ...current,
    report: {
      ...current.report,
      deterministic_payload: {
        facts: [
          { body: "Sun", property: "sign", value: "Sagittarius" },
          { body: "Sun", property: "house", value: 11 },
          { body: "Sun", property: "retrograde", value: false },
          { body: "Moon", property: "sign", value: "Cancer" },
        ],
        limitations: [],
      },
    },
  };
  await page.route(
    `**/api/v1/astrotype-v2/reports/${current.report.id}`,
    (route) => route.fulfill({ json: historical ? v2ReadyReport : response }),
  );
  for (const width of isMobile ? [320, 360, 390] : [1440])
    await test.step(`${width}px`, async () => {
      await page.setViewportSize({ width, height: 900 });
      const capture = async (
        target: import("@playwright/test").Locator,
        name: string,
      ) => {
        const path = info.outputPath(`chromium-${width}-${name}.png`);
        await target.screenshot({
          path,
          scale: "css",
          animations: "disabled",
          style: "nextjs-portal{visibility:hidden!important}",
        });
        await info.attach(`chromium-${width}-${name}`, {
          path,
          contentType: "image/png",
        });
      };
      const fits = async () =>
        expect(
          await page.evaluate(() => {
            const doc = document.documentElement;
            return [doc.clientWidth, doc.scrollWidth, window.scrollX];
          }),
        ).toEqual([width, width, 0]);
      historical = false;
      await page.goto("/report/v2/profile-1");
      const chapter = page.locator("#self-section-potential");
      await expect(chapter.locator("h2")).toHaveText(sections[9].title);
      await page.evaluate(() => document.fonts.ready);
      await fits();
      await capture(chapter, "chapter");
      const calculation = page.locator("#self-calculation");
      await expect(calculation).toContainText("Стрелец");
      await expect(
        calculation
          .locator(
            '[data-v2-calculation-block="planet_positions"] tbody td:nth-child(3)',
          )
          .first(),
      ).toHaveText("11");
      await capture(calculation, "rows");
      await calculation
        .getByRole("button", { name: "Пояснить термин: Ретроградность" })
        .first()
        .click();
      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByRole("button", { name: "Закрыть" }),
      ).toBeFocused();
      await fits();
      await capture(dialog, "help");
      expect(
        await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
      ).toBe(true);
      await expectWholeWords(
        page.locator(
          "#self-section-potential :is(h2,p), #self-calculation :is(h2,dt,dd), dialog :is(strong,dd)",
        ),
      );
      await page.keyboard.press("Escape");
      historical = true;
      await page.reload();
      const area = page.getByRole("region", { name: "Положения планет" });
      await expect(area.getByText("Стрелец")).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      await fits();
      await capture(
        page.locator('[data-v2-calculation-block="planet_positions"]'),
        "table",
      );
      await expectWholeWords(area.locator("th,td"));
      expect(await area.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(
        isMobile,
      );
      await area.evaluate((el) => {
        el.scrollLeft = el.scrollWidth;
      });
      await expect
        .poll(() =>
          area.evaluate((el) => {
            const box = el.getBoundingClientRect();
            const cell = el
              .querySelector("th:last-child")!
              .getBoundingClientRect();
            return cell.left >= box.left - 1 && cell.right <= box.right + 1;
          }),
        )
        .toBe(true);
      await fits();
    });
});

async function expectWholeWords(elements: import("@playwright/test").Locator) {
  const problems = await elements.evaluateAll((nodes) => {
    const errors: string[] = [];
    for (const node of nodes) {
      const box = node.getBoundingClientRect();
      const css = getComputedStyle(node);
      const available =
        node.clientWidth -
        parseFloat(css.paddingLeft) -
        parseFloat(css.paddingRight);
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const text = walker.currentNode as Text;
        for (const match of text.data.matchAll(/[а-яё]+/giu)) {
          const range = document.createRange();
          range.setStart(text, match.index);
          range.setEnd(text, match.index + match[0].length);
          const rects = Array.from(range.getClientRects());
          if (
            rects.some(
              (rect) => rect.left < box.left - 1 || rect.right > box.right + 1,
            )
          )
            errors.push(`clipped: ${match[0]}`);
          if (
            new Set(rects.map((rect) => rect.top)).size > 1 &&
            rects.reduce((total, rect) => total + rect.width, 0) <= available
          )
            errors.push(`split: ${match[0]}`);
        }
      }
    }
    return errors;
  });
  expect(problems).toEqual([]);
}

test("e29_10_17: plain chapters omit legacy decorations without losing saved V2 notes", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  let historical = false;
  await page.route(
    `**/api/v1/astrotype-v2/reports/${current.report.id}`,
    (route) => route.fulfill({ json: historical ? v2ReadyReport : current }),
  );
  await page.goto("/report/v2/profile-1");
  const chapters = page.locator("[data-v2-section-id]");
  await expect(chapters).toHaveCount(10);
  await expect(chapters.locator("aside, div:empty")).toHaveCount(0);
  historical = true;
  await page.reload();
  await expect(
    chapters.getByText("Как складывается общий ритм карты"),
  ).toBeVisible();
  await expect(chapters.locator("aside li")).toContainText([
    "Цельность",
    "Наблюдательность",
  ]);
});

type BrowserPage = import("@playwright/test").Page;
async function openPortrait(
  page: BrowserPage,
  response: unknown = current,
  hash = "",
) {
  await mockThemeMatrixApi(page);
  await page.route(
    `**/api/v1/astrotype-v2/reports/${current.report.id}`,
    (route) => route.fulfill({ json: response }),
  );
  await page.goto(`/report/v2/profile-1${hash}`);
  await expect(page.locator("#self-calculation")).toBeAttached();
}
const available = sections.filter(
  (s) => !["desires", "action"].includes(s.key),
);
const stopped = {
  report: {
    ...current.report,
    status: "partial",
    narrative_payload: { sections: available },
    missing_sections: sections
      .slice(4, 6)
      .map(({ key, title }) => ({ key, title })),
  },
  progress: {
    ...current.progress,
    status: "partial",
    ready_segments: 8,
    failed_segments: 2,
  },
};
async function outline(page: BrowserPage) {
  const list = page.getByRole("navigation", { name: "Разделы отчёта" });
  if (!(await list.isVisible()))
    await page
      .getByText("Содержание отчёта", { exact: true })
      .or(page.getByRole("button", { name: /^Главы/ }))
      .filter({ visible: true })
      .click();
  await expect(list).toBeVisible();
  return list;
}
for (const [kind, response, keys] of [
  ["published", current, sections.map((s) => s.key)],
  ["partial", stopped, available.map((s) => s.key)],
  ["legacy", legacy, legacyOrder],
  [
    "waiting",
    {
      report: {
        ...current.report,
        status: "deterministic_ready",
        narrative_payload: null,
      },
      progress: {
        ...current.progress,
        status: "deterministic_ready",
        ready_segments: 0,
      },
    },
    [],
  ],
] as const)
  test(`e29_10_08: ${kind} only links available chapters in saved order`, async ({
    page,
  }) => {
    await openPortrait(page, response);
    const headings = page.locator("[data-v2-section-id] h2");
    await expect(headings).toHaveCount(keys.length);
    if (kind === "waiting") {
      await expect(page.locator('a[href^="#self-section-"]')).toHaveCount(0);
      await expect(
        page.getByText("Содержание отчёта", { exact: true }),
      ).toHaveCount(0);
      return;
    }
    const list = await outline(page);
    const links = list.locator('a[href^="#self-section-"]');
    await expect(links).toHaveText(await headings.allTextContents());
    expect(
      await links.evaluateAll((nodes) =>
        nodes.map((a) => a.getAttribute("href")),
      ),
    ).toEqual(keys.map((key) => `#self-section-${key}`));
    expect(
      await list
        .locator("a")
        .evaluateAll((nodes) =>
          nodes.every(
            (a) =>
              document.querySelectorAll(a.getAttribute("href")!).length === 1,
          ),
        ),
    ).toBe(true);
    if (kind === "legacy") return;
    await expect(list.getByText("Взгляд на себя")).toBeVisible();
    if (kind === "partial") {
      await expect(list.getByText("Желания и поступки")).toHaveCount(0);
      await expect(
        page.getByText("Готово 8 из 10", { exact: true }),
      ).toHaveCount(1);
      for (const missing of sections.slice(4, 6))
        await expect(
          page.getByText(missing.title, { exact: true }),
        ).toHaveCount(1);
    }
  });

const longPortrait = structuredClone(current);
for (const section of longPortrait.report.narrative_payload.sections)
  section.body = Array.from(
    { length: 14 },
    (_, n) => `Абзац ${n + 1}. ${section.body.repeat(3)}`,
  ).join("\n\n");
test("e29_10_09: wide rail stays alongside prose through the last paragraph on a short screen", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 480 });
  await openPortrait(page, longPortrait);
  const rail = page.getByRole("navigation", { name: "Разделы отчёта" });
  const paragraph = page.locator("#self-section-potential p").last();
  await paragraph.evaluate((p) => p.scrollIntoView({ block: "center" }));
  await expect(rail).toBeInViewport({ ratio: 0.99, timeout: 2500 });
  const box = (await paragraph.boundingBox())!;
  expect(box.width).toBeGreaterThan(540);
  expect(box.x).toBeGreaterThan((await rail.boundingBox())!.width);
  const link = rail.getByRole("link", { name: sections[9].title });
  await link.focus();
  await expect(link).toBeInViewport({ ratio: 1 });
  await expect(paragraph).toBeInViewport();
  await page.keyboard.press("Enter");
  await expect(page.locator("#self-section-potential")).toBeFocused();
});

test("e29_10_10: passive 03 to 04 and back keeps focus, URL and history", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 650 });
  await openPortrait(page, longPortrait);
  const list = await outline(page);
  const first = list.getByRole("link").first();
  await first.focus();
  const state = () => page.evaluate(() => [location.href, history.length]);
  const before = await state();
  const clicks: string[] = [];
  page.on("request", (req) => {
    if (req.postData()?.includes("toc_click")) clicks.push(req.url());
  });
  await list.evaluate((node) =>
    node.addEventListener("click", () =>
      node.setAttribute("data-clicked", "yes"),
    ),
  );
  for (const i of [2, 3, 2]) {
    await page
      .locator(`#self-section-${sections[i].key} h2`)
      .evaluate((el) => el.scrollIntoView());
    const active = list.locator('[aria-current="location"]');
    await expect(active).toHaveCount(1, { timeout: 2500 });
    await expect(active).toHaveText(sections[i].title);
    await expect(active).toHaveAttribute("data-number", String(i + 1));
    await expect(first).toBeFocused();
    expect(await state()).toEqual(before);
  }
  await expect(list).not.toHaveAttribute("data-clicked", "yes");
  expect(clicks).toEqual([]);
});

test("e29_10_11: compact contents locks background and cancels three ways", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 480 });
  await openPortrait(page, longPortrait);
  const paragraph = page.locator("#self-section-closeness p").nth(4);
  await paragraph.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const trigger = page.getByRole("button", { name: /Главы.*7.*10/ });
  await expect(trigger).toBeInViewport({ ratio: 1, timeout: 2500 });
  const position = () => page.evaluate(() => scrollY);
  const y = await position();
  for (const mode of ["escape", "button", "backdrop"]) {
    await trigger.click();
    const sheet = page.getByRole("dialog", { name: "Содержание отчёта" });
    const close = sheet.getByRole("button", { name: "Закрыть" });
    await expect(close).toBeFocused();
    await expect(sheet.locator('[aria-current="location"]')).toBeInViewport({
      ratio: 1,
    });
    await trigger.evaluate((el) => el.focus());
    await expect(close).toBeFocused();
    await page.mouse.move(8, 8);
    await page.mouse.wheel(0, 540);
    await expect
      .poll(() =>
        page.evaluate(
          () => getComputedStyle(document.documentElement).overflowY,
        ),
      )
      .toBe("hidden");
    await sheet
      .locator("nav")
      .evaluate((el) => (el.scrollTop = el.scrollHeight));
    await expect(close).toBeInViewport({ ratio: 1 });
    if (mode === "escape") await page.keyboard.press("Escape");
    else if (mode === "button") await close.click();
    else await page.mouse.click(8, 8);
    await expect(sheet).toBeHidden();
    await expect(trigger).toBeFocused();
    expect(await position()).toBe(y);
  }
});

async function pick(page: BrowserPage, i: number) {
  const list = await outline(page);
  await list.getByRole("link", { name: sections[i].title }).click();
  const article = page.locator(`#self-section-${sections[i].key}`);
  await expect(article).toBeFocused();
  await expect(article.locator("h2")).toBeInViewport({ ratio: 1 });
  await expect
    .poll(() =>
      article.locator("h2").evaluate((el) => {
        const box = el.getBoundingClientRect();
        return el.contains(
          document.elementFromPoint(box.left + 2, box.top + 2),
        );
      }),
    )
    .toBe(true);
}
test("e29_10_12: deep link, repeated selection and Back preserve the original place", async ({
  page,
  context,
}) => {
  await openPortrait(page, longPortrait);
  await pick(page, 6);
  const source = page.locator("#self-section-closeness p").nth(6);
  await source.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const position = await page.evaluate(() => scrollY);
  await pick(page, 3);
  await expect(page).toHaveURL(/#self-section-emotions$/);
  const count = await page.evaluate(() => history.length);
  await page.evaluate(() => window.scrollBy(0, 350));
  await expect(page.locator("#self-section-emotions h2")).not.toBeInViewport();
  await pick(page, 3);
  expect(await page.evaluate(() => history.length)).toBe(count);
  await page.goBack();
  await expect(page).toHaveURL(/#self-section-closeness$/);
  await expect
    .poll(() => page.evaluate(() => scrollY), { timeout: 3000 })
    .toBe(position);
  const direct = await context.newPage();
  await openPortrait(direct, longPortrait, "#self-section-emotions");
  await expect(direct.locator("#self-section-emotions")).toBeFocused({
    timeout: 3000,
  });
  await expect(direct.locator("#self-section-emotions h2")).toBeInViewport();
  await direct.close();
});

test("e29_10_13: keyboard neighbors stop at edges and skip missing chapters", async ({
  page,
}) => {
  await openPortrait(page, stopped);
  const steps = (id: string) =>
    page.locator(`#self-section-${id}`).getByRole("navigation");
  await expect(steps("core").getByRole("link")).toHaveCount(1, {
    timeout: 2500,
  });
  const activate = async (id: string, index: number) => {
    const link = steps(id).getByRole("link", { name: sections[index].title });
    await link.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.locator(`#self-section-${sections[index].key}`),
    ).toBeFocused();
  };
  await activate("core", 1);
  await activate("emotions", 6);
  await activate("closeness", 3);
  await expect(steps("potential").getByRole("link")).toHaveCount(1);
  await activate("potential", 8);
});

test("e29_10_14: calculations return to the same paragraph after reflow; direct entry offers start", async ({
  page,
  context,
}) => {
  await openPortrait(page, longPortrait);
  const source = page.locator("#self-section-closeness p").nth(7);
  await source.evaluate((el) =>
    window.scrollBy(0, el.getBoundingClientRect().top - 10),
  );
  await page.getByRole("link", { name: "Карта и расчёты" }).click();
  const back = page.getByRole("button", { name: "Вернуться к тексту" });
  await expect(back).toBeInViewport({ timeout: 2000 });
  await page.setViewportSize({
    width: page.viewportSize()!.width < 800 ? 1440 : 360,
    height: 720,
  });
  await back.click();
  await expect(source).toBeFocused();
  await expect(source).toBeInViewport();
  const direct = await context.newPage();
  await openPortrait(direct, longPortrait, "#self-calculation");
  await direct.getByRole("button", { name: "К началу портрета" }).click();
  await expect(direct.locator("#self-section-core")).toBeFocused();
  await direct.close();
});

test("e29_10_15: resume is optional, scoped and cleared at logout", async ({
  page,
}) => {
  await openPortrait(page, longPortrait);
  const source = page.locator("#self-section-closeness p").nth(7);
  await source.evaluate((el) =>
    window.scrollBy(0, el.getBoundingClientRect().top - 10),
  );
  const bookmarks = () =>
    page.evaluate(() =>
      Object.keys(localStorage)
        .filter((k) => k.startsWith("self:place:"))
        .map((k) => JSON.parse(localStorage[k])),
    );
  await expect
    .poll(bookmarks, { timeout: 3500 })
    .toEqual([{ key: "closeness", paragraph: 7 }]);
  await page.goto("/report/v2/profile-1");
  const resume = page.getByRole("button", {
    name: `Продолжить · ${sections[6].title}`,
  });
  await expect(resume).toBeVisible();
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await resume.click();
  await expect(source).toBeFocused();
  await page.goto("/report/v2/profile-1#self-section-emotions");
  await expect(page.locator("#self-section-emotions")).toBeFocused();
  await expect(resume).toHaveCount(0);
  await page.goto("/report/v2/profile-2");
  await expect(page.locator("#self-section-core")).toBeAttached();
  await expect(page.getByRole("button", { name: /Продолжить ·/ })).toHaveCount(
    0,
  );
  await page.route("**/api/v1/astrotype-v2/reports", (route) =>
    route.fulfill({
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        status: "already_exists",
        report_id: "second",
        links: { report: "/api/v1/astrotype-v2/reports/second" },
      },
    }),
  );
  await page.route("**/api/v1/astrotype-v2/reports/second", (route) =>
    route.fulfill({
      json: {
        report: { ...longPortrait.report, id: "second" },
        progress: { ...current.progress, report_id: "second" },
      },
    }),
  );
  await page.goto("/report/v2/profile-1");
  await expect(page.locator("#self-section-core")).toBeAttached();
  await expect(page.getByRole("button", { name: /Продолжить ·/ })).toHaveCount(
    0,
  );
  await page.getByRole("link", { name: "В кабинет" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.route("**/api/v1/auth/logout", (route) =>
    route.fulfill({ status: 204 }),
  );
  const menu = page.getByRole("button", { name: "Открыть меню" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("button", { name: "Выйти", exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
  expect(await bookmarks()).toEqual([]);
});
test("e29_10_15: blocked bookmark storage does not prevent navigation", async ({
  page,
}) => {
  await page.addInitScript(() => {
    for (const method of ["getItem", "setItem"] as const) {
      const original = Storage.prototype[method];
      Storage.prototype[method] = function (key: string, value?: string) {
        if (key.startsWith("self:place:")) throw new Error("denied");
        return Reflect.apply(original, this, [key, value]);
      };
    }
  });
  await openPortrait(page, longPortrait);
  await pick(page, 6);
});

for (const theme of ["dark", "light"] as const)
  test(`e29_10_16: ${theme} actual container boundary and resized modal`, async ({
    page,
  }) => {
    await setStoredTheme(page, theme);
    await openPortrait(page, longPortrait);
    await expect(page.locator("html")).toHaveClass(new RegExp(theme));
    const size = (width: number) =>
      page.setViewportSize({ width, height: 640 });
    const bar = page.locator("[data-self-toolbar]");
    const list = page.getByRole("navigation", { name: "Разделы отчёта" });
    for (const scale of [100, 125]) {
      await page.evaluate(
        (percent) => (document.documentElement.style.fontSize = `${percent}%`),
        scale,
      );
      let low = 820,
        high = 1600;
      while (high - low > 1) {
        const mid = Math.floor((high + low) / 2);
        await size(mid);
        if (await bar.isVisible()) low = mid;
        else high = mid;
      }
      console.log(theme, scale, low, high);
      for (const width of [low, high, low]) {
        await size(width);
        if (width === low) {
          await expect(list).toHaveCount(0);
          await bar.getByRole("button").click();
          await expect(page.getByRole("dialog")).toBeVisible();
        } else {
          await expect(page.getByRole("dialog")).toBeHidden();
          await expect(bar).toBeHidden();
          await expect(page.locator("html")).not.toHaveCSS(
            "overflow-y",
            "hidden",
          );
        }
        await expect(list).toHaveCount(1);
        const links = list.locator("a[data-number]");
        await expect(links).toHaveText(sections.map((s) => s.title));
        expect(
          await links.evaluateAll((nodes) =>
            nodes.every(
              (el) =>
                el.clientHeight >= 44 &&
                el.scrollHeight <= el.clientHeight + 1 &&
                el.scrollWidth <= el.clientWidth + 1,
            ),
          ),
        ).toBe(true);
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth),
        ).toBe(width);
      }
      await page.keyboard.press("Escape");
    }
  });

test("e29_t10: compare the previous edition, jump 07 to 04 and return after reflow", async ({
  page,
  isMobile,
}) => {
  const width = isMobile ? 360 : 1440;
  await page.setViewportSize({ width, height: 720 });
  let old = true;
  await mockThemeMatrixApi(page);
  const orders: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST" && req.url().endsWith("/astrotype-v2/reports"))
      orders.push(req.url());
  });
  await page.route(
    `**/api/v1/astrotype-v2/reports/${current.report.id}`,
    (route) => route.fulfill({ json: old ? v2ReadyReport : longPortrait }),
  );
  const paragraph = page.locator("[data-v2-section-id] p").first();
  const measure = async () => {
    await expect(paragraph).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    return paragraph.evaluate((el) => el.getBoundingClientRect().width);
  };
  await page.goto("/report/v2/profile-1");
  const previous = await measure();
  old = false;
  await page.reload();
  await expect(page.locator("#self-section-closeness")).toBeAttached();
  const present = await measure();
  console.log("T10 CSS px", { width, previous, present });
  const count = orders.length;
  const toMiddle = async (key: string) => {
    const p = page.locator(`#self-section-${key} p`).nth(7);
    await p.evaluate((el) =>
      window.scrollBy(0, el.getBoundingClientRect().top - 10),
    );
    await expect(p).toBeInViewport();
    return p;
  };
  await toMiddle("closeness");
  const bar = page.locator("[data-self-toolbar]");
  const active = page
    .getByRole("navigation", { name: "Разделы отчёта" })
    .locator('[aria-current="location"]');
  if (isMobile) await expect(bar.getByRole("button")).toHaveText(/7\/10/);
  else await expect(active).toHaveText(sections[6].title);
  await pick(page, 3);
  if (isMobile) await expect(bar.getByRole("button")).toHaveText(/4\/10/);
  else await expect(active).toHaveText(sections[3].title);
  const source = await toMiddle("emotions");
  await page.getByRole("link", { name: "Карта и расчёты" }).click();
  const back = page.getByRole("button", { name: "Вернуться к тексту" });
  await expect(back).toBeInViewport();
  await page.setViewportSize({ width: isMobile ? 1440 : 360, height: 720 });
  await back.click();
  await expect(source).toBeFocused();
  await expect(source).toBeInViewport();
  expect(orders).toHaveLength(count);
});

test("e29_t10: an interrupted upgrade does not mix drafts with the reopened publication", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000091";
  const report_id = "00000000-0000-4000-8000-000000000092";
  let reopen = false;
  const progress = {
    ...current.progress,
    generation_id,
    report_id,
    status: "partial",
    ready_segments: 9,
    failed_segments: 1,
  };
  await page.route(`**${api}`, (route) =>
    route.fulfill({
      status: reopen ? 200 : 202,
      json: {
        contract_version: "astrotype_v2_generation_job_v1",
        profile_id: "profile-1",
        ...(reopen
          ? {
              status: "already_exists",
              report_id: v2ReadyReport.report.id,
              links: { report: `${api}/${v2ReadyReport.report.id}` },
            }
          : { status: "queued", generation_id }),
      },
    }),
  );
  await page.route(`**${api}/generations/${generation_id}`, (route) =>
    route.fulfill({ json: progress }),
  );
  await page.route(`**${api}/${report_id}`, (route) =>
    route.fulfill({
      json: {
        report: {
          ...current.report,
          id: report_id,
          status: "partial",
          narrative_payload: null,
        },
        progress,
      },
    }),
  );
  await page.goto("/report/v2/profile-1");
  await expect(
    page.getByText("Часть текстовых разделов недоступна"),
  ).toBeVisible();
  await expect(page.locator("[data-v2-section-id]")).toHaveCount(0);
  reopen = true;
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Ваш внутренний рисунок" }),
  ).toBeVisible();
  await expect(page.getByText(/Вы соединяете внимательность/)).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: /Подготовить недостающую|Продолжить подготовку/,
    }),
  ).toHaveCount(0);
});

test("e29_t10: tablet path 01 to 07 to 04 to 10, calculations and back", async ({
  page,
}) => {
  await page.setViewportSize({ width: 820, height: 980 });
  await openPortrait(page, longPortrait);
  for (const i of [0, 6, 3, 9]) await pick(page, i);
  const source = page.locator("#self-section-potential p").nth(7);
  await source.evaluate((el) =>
    scrollBy(0, el.getBoundingClientRect().top - 10),
  );
  await page.getByRole("link", { name: "Карта и расчёты" }).click();
  await page.getByRole("button", { name: "Вернуться к тексту" }).click();
  await expect(source).toBeFocused();
  await expect(source).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    820,
  );
});

test("e29_11_02: only complete Self publications offer PDF", async ({
  page,
}) => {
  await openPortrait(page, stopped);
  const button = page.getByRole("button", { name: /Скачать PDF/ });
  await expect(button).toHaveCount(0);
  await page.route(
    `**/api/v1/astrotype-v2/reports/${current.report.id}`,
    (route) => route.fulfill({ json: current }),
  );
  await page.reload();
  await expect(button).toBeEnabled();
});

test("e29_14_08: explicit separate edition, resume and retry without losing the publication", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const generation_id = "00000000-0000-4000-8000-000000000081";
  const report_id = "00000000-0000-4000-8000-000000000082";
  const writes: unknown[] = [];
  let complete = false;
  let release!: () => void;
  const slow = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**${api}**`, async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    if (req.method() === "POST") {
      const body = req.postDataJSON();
      writes.push(body);
      if (path === api && !body.upgrade)
        return route.fulfill({
          json: {
            status: "already_exists",
            profile_id: "profile-1",
            report_id: legacy.report.id,
          },
        });
      if (path === api) {
        await slow;
        return route.fulfill({
          status: 202,
          json: {
            profile_id: "profile-1",
            previous_report_id: legacy.report.id,
            narrative_version: "self_v3",
            generation_id,
            report_id,
            status: "queued",
          },
        });
      }
      if (path === `${api}/${report_id}/regenerate`) {
        complete = true;
        return route.fulfill({
          json: {
            generation_id,
            report_id,
            retry_id: "retry",
            narrative_version: "self_v3",
            status: "queued",
          },
        });
      }
    }
    if (path === `${api}/${legacy.report.id}`)
      return route.fulfill({
        json: {
          ...legacy,
          can_upgrade: writes.length === 1,
          candidate_report_id: writes.length > 1 ? report_id : null,
          active_report_id: legacy.report.id,
        },
      });
    const progress = {
      ...current.progress,
      generation_id,
      report_id,
      ...(!complete
        ? {
            status: "partial",
            ready_segments: 9,
            failed_segments: 1,
            can_retry: true,
          }
        : {}),
    };
    if (
      path === `${api}/generations/${generation_id}` ||
      path === `${api}/${report_id}/progress`
    )
      return route.fulfill({ json: progress });
    if (path === `${api}/${report_id}`)
      return route.fulfill({
        json: {
          active_report_id: report_id,
          report: { ...current.report, id: report_id, status: progress.status },
          progress,
        },
      });
    return route.abort();
  });
  await page.goto("/report/v2/profile-1");
  const old = page.getByText("Текст главы 6.");
  await expect(old).toBeVisible();
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await button("Обновить портрет").click({ timeout: 4000 });
  await expect(page.getByText(/отдельную редакцию/)).toBeVisible();
  await button("Отмена").click();
  expect(writes).toHaveLength(1);
  await button("Обновить портрет").click();
  await button("Создать новую редакцию").evaluate((b) => {
    (b as HTMLElement).click();
    (b as HTMLElement).click();
  });
  await expect.poll(() => writes.length).toBe(2);
  await expect(old).toBeVisible();
  expect(writes[1]).toEqual({
    profile_id: "profile-1",
    force: false,
    upgrade: true,
    request_id: expect.stringMatching(/^[a-f0-9-]{36}$/),
  });
  release();
  await expect(page.getByText(/Готово 9 из 10/)).toBeVisible();
  await expect(old).toBeVisible();
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  await expect(old).toBeVisible();
  await expect(page.getByText(/Готово 9 из 10/)).toBeVisible();
  expect(
    writes.filter((w) => (w as { upgrade?: boolean }).upgrade),
  ).toHaveLength(1);
  await button("Продолжить подготовку редакции").click();
  await expect(page.getByText(sections[9].body)).toBeVisible();
  expect(writes.at(-1)).toEqual({ scope: "failed_only", generation_id });
  await expect(old).toHaveCount(0);
});

for (const theme of ["light", "dark"] as const) {
  test(`e29_14_09: ${theme} history switches saved web and PDF identities using only GET`, async ({
    page,
  }) => {
    await checkEditionHistory(page, theme);
  });
}

async function checkEditionHistory(page: BrowserPage, theme: "light" | "dark") {
  // Start in system mode with the opposite preference, including after reload.
  await page.emulateMedia({
    colorScheme: theme === "light" ? "dark" : "light",
  });
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const active_report_id = "00000000-0000-4000-8000-000000000091";
  const previous_report_id = legacy.report.id;
  const navigation = {
    active_report_id,
    previous_report_id,
    history: [
      {
        report_id: previous_report_id,
        narrative_version: "self_v2",
        created_at: "2026-03-01T10:00:00Z",
      },
      {
        report_id: active_report_id,
        narrative_version: "self_v3",
        created_at: "2026-03-02T10:00:00Z",
      },
    ],
  };
  const calls: string[] = [];
  await page.route(`**${api}**`, (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    calls.push(`${req.method()} ${path}`);
    if (path === api)
      return route.fulfill({
        json: {
          status: "already_exists",
          profile_id: "profile-1",
          report_id: active_report_id,
        },
      });
    if (path.endsWith("/pdf"))
      return route.fulfill({
        contentType: "application/pdf",
        body: "%PDF-1.4",
      });
    if (path === `${api}/${previous_report_id}`)
      return route.fulfill({
        json: { ...legacy, ...navigation, can_upgrade: false },
      });
    if (path === `${api}/${active_report_id}`)
      return route.fulfill({
        json: {
          ...navigation,
          can_upgrade: true, // Older servers allowed another order on a finished V3.
          report: { ...current.report, id: active_report_id },
          progress: { ...current.progress, report_id: active_report_id },
        },
      });
    return route.abort();
  });
  await page.goto("/report/v2/profile-1");
  const last = page.getByText(sections[9].body);
  await expect(last).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Обновить портрет" }),
  ).toHaveCount(0);
  const toggle = page.getByRole("button", {
    name: theme === "light" ? "Включить светлую тему" : "Включить тёмную тему",
  });
  await expect(toggle).toBeEnabled();
  await expect(toggle).toBeInViewport({ ratio: 1 });
  if (test.info().project.use.hasTouch) await toggle.tap();
  else await toggle.press("Enter");
  const root = page.locator("html");
  await expect(root).toHaveClass(new RegExp(theme));
  expect(
    await page.evaluate(() => localStorage.getItem("astrotype-theme")),
  ).toBe(theme);
  await page.reload();
  await expect(last).toBeVisible();
  await expect(root).toHaveClass(new RegExp(theme));
  calls.length = 0;
  await page
    .getByText("История редакций", { exact: true })
    .click({ timeout: 4000 });
  await page.getByRole("button", { name: /Предыдущая редакция/ }).click();
  await expect(
    page.getByRole("heading", { name: "Глава 1", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Текст главы 6.")).toBeVisible();
  await expect(last).toHaveCount(0);
  await expect(root).toHaveClass(new RegExp(theme));
  const pdf = page.getByRole("button", { name: /Скачать PDF/ });
  await pdf.click();
  await expect
    .poll(() => calls.at(-1))
    .toBe(`GET ${api}/${previous_report_id}/pdf`);
  await page.getByRole("button", { name: "К текущей редакции" }).click();
  await expect(last).toBeVisible();
  await expect(
    page.getByRole("heading", { name: sections[0].title, exact: true }),
  ).toBeVisible();
  await pdf.click();
  await expect
    .poll(() => calls.at(-1))
    .toBe(`GET ${api}/${active_report_id}/pdf`);
  expect(calls).toEqual([
    `GET ${api}/${previous_report_id}`,
    `GET ${api}/${previous_report_id}/pdf`,
    `GET ${api}/${active_report_id}`,
    `GET ${api}/${active_report_id}/pdf`,
  ]);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
}

test("e29_14_08: lost receipt keeps the old PDF and reuses consent key only after confirmation", async ({
  page,
}) => {
  await mockThemeMatrixApi(page);
  const api = "/api/v1/astrotype-v2/reports";
  const keys: string[] = [];
  const id = legacy.report.id;
  await page.route(`**${api}`, (route) => {
    const body = route.request().postDataJSON();
    if (!body.upgrade)
      return route.fulfill({
        json: {
          status: "already_exists",
          profile_id: "profile-1",
          report_id: id,
        },
      });
    keys.push(body.request_id);
    return keys.length === 1
      ? route.abort()
      : route.fulfill({
          status: 409,
          json: { detail: "Upgrade not available" },
        });
  });
  await page.route(`**${api}/${id}`, (route) =>
    route.fulfill({
      json: { ...legacy, active_report_id: id, can_upgrade: true },
    }),
  );
  await page.route(`**${api}/${id}/pdf`, (route) =>
    route.fulfill({ contentType: "application/pdf", body: "%PDF-1.4" }),
  );
  await page.goto("/report/v2/profile-1");
  for (const count of [0, 1]) {
    await page.getByRole("button", { name: "Обновить портрет" }).click();
    expect(keys).toHaveLength(count);
    await page.getByRole("button", { name: "Создать новую редакцию" }).click();
    await expect(
      page.getByText(/Не удалось подтвердить статус новой редакции/),
    ).toBeVisible();
    await expect(page.getByText("Текст главы 6.")).toBeVisible();
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: /Скачать PDF/ }).click();
    expect((await download).suggestedFilename()).toContain(id);
    if (!count) await page.reload();
  }
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
});
