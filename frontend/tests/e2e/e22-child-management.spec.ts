import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./support/test";
import { mockE22Child } from "./support/mock-e22-child";

test("unknown birth time is a complete creation path and edits explain immutable history", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  await page.goto("/products/child");
  await page.getByRole("button", { name: "Добавить ребёнка" }).click();
  await page.getByLabel("Имя или псевдоним").fill("Лисёнок");
  await page.getByLabel("Дата рождения").fill("2021-05-12");
  await expect(
    page.getByLabel("Время неизвестно", { exact: true }),
  ).toBeChecked();
  await expect(
    page.getByText("Не нужно угадывать время.", { exact: false }),
  ).toBeVisible();
  await page.getByLabel("Место рождения").fill("Москва");
  await page.getByRole("button", { name: "Москва, Россия" }).click();
  await page.screenshot({
    path: test.info().outputPath("child-create-populated.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Сохранить ребёнка" }).click();
  await expect(
    page.getByRole("heading", { name: "Ваши наблюдения: Лисёнок" }),
  ).toBeVisible();
  expect(state.lastCreate?.birth_time).toBeNull();
  expect(state.lastCreate?.birth_time_confidence).toBe("unknown");
  await page.getByRole("button", { name: "Изменить данные: Лисёнок" }).click();
  await expect(page.getByText(/новую версию карты/)).toBeVisible();
  await page.getByLabel("Приблизительное время", { exact: true }).check();
  await expect(page.getByText(/устойчивые во временном окне/)).toBeVisible();
  await page.getByLabel("Время рождения", { exact: true }).fill("12:30");
  await page
    .getByRole("button", { name: "Сохранить изменения: Лисёнок" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Ваши наблюдения: Лисёнок" }),
  ).toBeVisible();
  expect(state.unhandled).toEqual([]);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
});

test("expired session preserves saved observations read-only", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  await page.goto("/products/child");
  await page.getByRole("button", { name: "Выбрать Миша" }).click();
  await page.getByRole("radio", { name: "Спокойная пауза рядом" }).check();
  await expect(
    page.getByRole("status").filter({ hasText: "Сохранено" }),
  ).toBeVisible();
  state.expire = true;
  await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
  await expect(
    page.getByRole("link", { name: "Войти снова" }).first(),
  ).toBeVisible();
  await expect(
    page.getByRole("radio", { name: "Спокойная пауза рядом" }),
  ).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Изменить данные: Миша" }),
  ).toBeDisabled();
  expect(state.drafts["child-a"]).toEqual({ support: "pause" });
});

test("session expiry at confirmation disables repeat submission and preserves review", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  await page.goto("/products/child");
  await page.getByRole("button", { name: "Выбрать Миша" }).click();
  await page.getByRole("radio", { name: "Спокойная пауза рядом" }).check();
  await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
  await page.getByRole("button", { name: "Проверить ответы" }).click();
  await page.getByRole("checkbox", { name: /Подтверждаю/ }).check();
  state.expire = true;
  await page
    .getByRole("button", { name: "Подтвердить и создать отчёт" })
    .click();
  await expect(page.getByRole("link", { name: "Войти снова" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Подтвердить и создать отчёт" }),
  ).toBeDisabled();
  expect(state.creates).toEqual([]);
});

test("generation link resumes the server-owned job for the selected child", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  await page.goto(
    "/products/child?child_id=child-a&generation_id=generation-a",
  );
  await expect(
    page.getByRole("heading", { name: "Ваши наблюдения: Миша" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Читать готовую часть" }),
  ).toBeVisible();
  expect(state.completions).toBe(0);
  expect(state.creates).toEqual([]);
});

for (const terminalStatus of ["ready", "failed"] as const) {
  test(`lost report response recovers the original job on reload (${terminalStatus})`, async ({
    page,
  }) => {
    const state = await mockE22Child(page);
    const reportPosts: { key: string; body: unknown }[] = [];
    const jobs = new Map<string, string>();
    const polls: string[] = [];
    let denyReplay = false;
    await page.route("**/api/v1/child/reports", async (route) => {
      const request = route.request();
      expect(request.method()).toBe("POST");
      const key = request.headers()["idempotency-key"];
      reportPosts.push({ key, body: request.postDataJSON() });
      if (denyReplay) return route.fulfill({ status: 401, json: {} });
      // The service commits first. Only the first response is lost in transit.
      if (!jobs.has(key)) jobs.set(key, `lost-job-${jobs.size + 1}`);
      if (reportPosts.length === 1) return route.abort("connectionreset");
      return route.fulfill({
        status: 202,
        json: {
          generation_id: jobs.get(key),
          report_id: null,
          source_report_id: null,
          status: "queued",
        },
      });
    });
    await page.route("**/api/v1/child/generations/lost-job-*", (route) => {
      expect(route.request().method()).toBe("GET");
      const id =
        new URL(route.request().url()).pathname.split("/").at(-1) ?? "";
      expect([...jobs.values()]).toContain(id);
      polls.push(id);
      return route.fulfill({
        json: {
          generation_id: id,
          child_id: "child-a",
          operation: "full_report",
          status: terminalStatus,
          report_id: terminalStatus === "ready" ? "report-a" : null,
          source_report_id: null,
          error_code: null,
          next_retry_at: null,
          can_retry: terminalStatus === "failed",
          poll_after_ms: 100,
        },
      });
    });

    await page.goto("/products/child");
    await page.getByRole("button", { name: "Выбрать Миша" }).click();
    await page.getByRole("radio", { name: "Спокойная пауза рядом" }).check();
    await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
    await page.getByRole("button", { name: "Проверить ответы" }).click();
    await page.getByRole("checkbox", { name: /Подтверждаю/ }).check();
    await page
      .getByRole("button", { name: "Подтвердить и создать отчёт" })
      .click();
    await expect(
      page.getByText(/Не удалось сохранить или загрузить/),
    ).toBeVisible();
    expect(jobs.size).toBe(1);
    expect(reportPosts[0]).toEqual({
      key: expect.any(String),
      body: {
        child_profile_id: "child-a",
        questionnaire_session_id: "session-child-a",
      },
    });
    expect(polls).toEqual([]);

    const browserState = await page.evaluate(() =>
      JSON.stringify({
        url: location.href,
        history: history.state,
        session: { ...sessionStorage },
        local: { ...localStorage },
      }),
    );
    for (const value of [
      "Миша",
      "2021-05-12",
      "Москва",
      "soothing_role",
      "pause",
      "together",
    ]) {
      expect(browserState).not.toContain(value);
    }

    if (terminalStatus === "ready") {
      denyReplay = true;
      await page.reload();
      await expect(
        page.getByRole("link", { name: "Войти снова" }),
      ).toHaveAttribute("href", "/login?next=%2Fproducts%2Fchild");
      expect(reportPosts).toEqual([reportPosts[0], reportPosts[0]]);
      expect(polls).toEqual([]);
      denyReplay = false;
    }

    const status = page.getByRole("status").filter({
      hasText:
        terminalStatus === "ready"
          ? "Отчёт готов."
          : "Не удалось подготовить отчёт.",
    });
    await page.reload();
    await expect(status).toBeVisible();
    const attempts = terminalStatus === "ready" ? 3 : 2;
    expect(reportPosts).toEqual(Array(attempts).fill(reportPosts[0]));
    expect(new Set(polls)).toEqual(new Set(["lost-job-1"]));
    await expect(
      page.getByRole("link", { name: "Вернуться к подготовке" }),
    ).toHaveAttribute(
      "href",
      "/products/child?child_id=child-a&generation_id=lost-job-1",
    );

    const previousPolls = polls.length;
    await page.reload();
    await expect(status).toBeVisible();
    expect(polls.length).toBeGreaterThan(previousPolls);
    expect(new Set(polls)).toEqual(new Set(["lost-job-1"]));
    expect(reportPosts).toHaveLength(attempts);
    expect(jobs.size).toBe(1);
    expect(state.completions).toBe(1);
    expect(state.retryKeys).toEqual([]);
    expect(state.unhandled).toEqual([]);
    await expect(
      page.getByRole("button", { name: "Подтвердить и создать отчёт" }),
    ).toHaveCount(0);

    if (terminalStatus === "ready") {
      await page.getByRole("button", { name: "Изменить данные: Миша" }).click();
      await page.getByLabel("Приблизительное время", { exact: true }).check();
      await page.getByLabel("Время рождения", { exact: true }).fill("12:30");
      await page
        .getByRole("button", { name: "Сохранить изменения: Миша" })
        .click();
      await expect(
        page.getByRole("checkbox", { name: /Подтверждаю/ }),
      ).toBeEnabled();
      expect(reportPosts).toHaveLength(attempts);
      expect(state.children[0].birth_time_confidence).toBe("approximate");
      await page.getByRole("checkbox", { name: /Подтверждаю/ }).check();
      await page
        .getByRole("button", { name: "Подтвердить и создать отчёт" })
        .click();
      await expect(status).toBeVisible();
      expect(reportPosts).toHaveLength(attempts + 1);
      expect(reportPosts[attempts].key).not.toBe(reportPosts[0].key);
      expect(reportPosts[attempts].body).toEqual(reportPosts[0].body);
      expect(jobs.size).toBe(2);
      expect(new Set(polls)).toEqual(new Set(["lost-job-1", "lost-job-2"]));
      expect(state.retryKeys).toEqual([]);

      await page.getByRole("button", { name: "Изменить данные: Миша" }).click();
      await page.getByRole("button", { name: "Отмена", exact: true }).click();
      await expect(status).toBeVisible();
      expect(reportPosts).toHaveLength(attempts + 1);

      await page.getByRole("link", { name: "Читать готовую часть" }).click();
      const regenerate = page.waitForRequest(
        "**/api/v1/child/reports/report-a/regenerate",
      );
      await page
        .getByRole("button", { name: "Повторить недоступные пояснения: Миша" })
        .click();
      const request = await regenerate;
      expect(request.method()).toBe("POST");
      expect(request.postDataJSON()).toEqual({ scope: "failed_sections" });
      expect(reportPosts.map(({ key }) => key)).not.toContain(
        request.headers()["idempotency-key"],
      );
      expect(reportPosts).toHaveLength(attempts + 1);
    }
  });
}

test("pending submission is isolated by authenticated account and selected child", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  let account = "adult-a";
  await page.route("**/api/v1/users/me", (route) =>
    route.fulfill({ json: { id: account, name: "Родитель", is_active: true } }),
  );
  const posts: { key: string; body: unknown }[] = [];
  await page.route("**/api/v1/child/reports", (route) => {
    const request = route.request();
    posts.push({
      key: request.headers()["idempotency-key"],
      body: request.postDataJSON(),
    });
    if (posts.length === 1) return route.abort("connectionreset");
    if (posts.length <= 3) return route.fulfill({ status: 503, json: {} });
    return route.fulfill({
      status: 202,
      json: {
        generation_id: "isolated-job",
        status: "queued",
        report_id: null,
      },
    });
  });
  await page.route("**/api/v1/child/generations/isolated-job", (route) =>
    route.fulfill({
      json: {
        generation_id: "isolated-job",
        child_id: "child-a",
        status: "ready",
        report_id: "report-a",
        source_report_id: null,
        operation: "full_report",
        error_code: null,
        next_retry_at: null,
        can_retry: false,
      },
    }),
  );
  await page.goto("/products/child");
  const childA = page.getByRole("button", { name: "Выбрать Миша" });
  const childB = page.getByRole("button", { name: "Выбрать Саша" });
  const recover = page.getByRole("button", {
    name: "Восстановить отправку отчёта",
  });
  await childA.click();
  await page.getByRole("radio", { name: "Спокойная пауза рядом" }).check();
  await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
  await page.getByRole("button", { name: "Проверить ответы" }).click();
  await page.getByRole("checkbox", { name: /Подтверждаю/ }).check();
  const create = page.getByRole("button", {
    name: "Подтвердить и создать отчёт",
  });
  await create.click();
  await expect(recover).toBeEnabled();
  await childB.click();
  await expect(
    page.getByRole("radio", { name: "Обсуждаем заранее" }),
  ).toBeVisible();
  expect(posts).toHaveLength(1);
  await childA.click();
  await expect(recover).toBeEnabled();
  await expect(create).toHaveCount(0);
  expect(posts).toEqual([posts[0], posts[0]]);

  // Keep the mock child IDs identical across accounts to exercise the scope.
  account = "adult-b";
  await page.goto("/products/child?child_id=child-a");
  await expect(create).toBeVisible();
  expect(posts).toHaveLength(2);

  account = "adult-a";
  await page.goto("/products/child?child_id=child-b");
  await expect(
    page.getByRole("radio", { name: "Обсуждаем заранее" }),
  ).toBeVisible();
  expect(posts).toHaveLength(2);
  await childA.click();
  await expect(recover).toBeEnabled();
  await expect(create).toHaveCount(0);
  expect(posts).toEqual(Array(3).fill(posts[0]));
  await recover.click();
  await expect(
    page.getByRole("status").filter({ hasText: "Отчёт готов." }),
  ).toBeVisible();
  expect(posts).toEqual(Array(4).fill(posts[0]));
  expect(state.completions).toBe(1);
  expect(state.retryKeys).toEqual([]);
  expect(state.unhandled).toEqual([]);
});

for (const resume of ["reload", "login", "switch", "account"] as const) {
  test(`lost explicit retry response requires a click with the same key after ${resume}`, async ({
    page,
  }) => {
    const state = await mockE22Child(page);
    const generationPath = "**/api/v1/child/generations/failed-job";
    const retryPosts: { key: string; body: string | null }[] = [];
    let published = true;
    let successorKey: string | undefined;
    let account = "adult-a";
    let expired = false;
    const sourceReads: string[] = [];
    let successorReads = 0;
    await page.route("**/api/v1/users/me", (route) =>
      route.fulfill({
        json: { id: account, name: "Родитель", is_active: true },
      }),
    );
    await page.route("**/api/v1/auth/login", (route) => {
      expired = false;
      return route.fulfill({ json: {} });
    });
    await page.route(generationPath, (route) => {
      sourceReads.push(account);
      if (expired) return route.fulfill({ status: 401, json: {} });
      return route.fulfill({
        json: {
          generation_id: "failed-job",
          child_id: "child-a",
          source_report_id: null,
          operation: "full_report",
          status: "failed",
          report_id: published ? "report-a" : null,
          can_retry: !published && !successorKey,
          next_retry_at: null,
          error_code:
            resume === "reload"
              ? "child_generation_permanent_failure"
              : "generation_attempts_exhausted",
        },
      });
    });
    await page.route("**/api/v1/child/generations/successor-job", (route) => {
      expect(route.request().method()).toBe("GET");
      successorReads++;
      expect(successorKey).toBeTruthy();
      return route.fulfill({
        json: {
          generation_id: "successor-job",
          child_id: "child-a",
          report_id: "report-a",
          source_report_id: null,
          operation: "full_report",
          status: "ready",
          error_code: null,
          next_retry_at: null,
          can_retry: false,
        },
      });
    });
    await page.route(`${generationPath}/retry`, (route) => {
      const request = route.request();
      expect(request.method()).toBe("POST");
      retryPosts.push({
        key: request.headers()["idempotency-key"],
        body: request.postData(),
      });
      if (!successorKey) {
        successorKey = request.headers()["idempotency-key"];
        return route.abort("connectionreset");
      }
      expect(request.headers()["idempotency-key"]).toBe(successorKey);
      return route.fulfill({
        status: 202,
        json: {
          generation_id: "successor-job",
          status: "queued",
          report_id: null,
          source_report_id: null,
        },
      });
    });
    const retry = page.getByRole("button", {
      name: "Повторить подготовку отчёта",
    });
    const failed = page
      .getByRole("status")
      .filter({ hasText: "Не удалось подготовить отчёт." });
    await page.goto(
      "/products/child?child_id=child-a&generation_id=failed-job",
    );
    await expect(failed).toBeVisible();
    await expect(retry).toHaveCount(0);
    published = false;
    await page.reload();
    await expect(retry).toBeEnabled();
    expect(retryPosts).toEqual([]);
    await retry.click();
    await expect(
      page.getByText(/Не удалось сохранить или загрузить/),
    ).toBeVisible();
    expect(retryPosts).toEqual([{ key: expect.any(String), body: null }]);

    const childA = page.getByRole("button", { name: "Выбрать Миша" });
    const childB = page.getByRole("button", { name: "Выбрать Саша" });
    const recover = page.getByRole("button", {
      name: "Восстановить запрос повторной подготовки",
    });
    if (resume === "login") {
      expired = true;
      await page.reload();
      const login = page.getByRole("link", { name: "Войти снова" });
      await expect(login).toHaveAttribute(
        "href",
        "/login?next=%2Fproducts%2Fchild",
      );
      await login.click();
      await page.getByLabel("Email").fill("parent@example.test");
      await page.getByLabel("Пароль", { exact: true }).fill("fixture-password");
      await page.getByRole("button", { name: "Войти", exact: true }).click();
      await expect(page).toHaveURL(/\/products\/child$/);
      await childA.click();
    } else if (resume === "switch") {
      const priorReads = sourceReads.length;
      await childB.click();
      await expect(page).toHaveURL(/child_id=child-b$/);
      await page.reload();
      await expect(
        page.getByRole("radio", { name: "Короткий разговор" }),
      ).toBeChecked();
      await expect(recover).toHaveCount(0);
      expect(sourceReads).toHaveLength(priorReads);

      await childA.click();
    } else if (resume === "account") {
      const priorReads = sourceReads.length;
      // The same opaque child ID in another account cannot resolve A's intent.
      account = "adult-b";
      await page.goto("/products/child?child_id=child-a");
      await expect(
        page.getByRole("radio", { name: "Спокойная пауза рядом" }),
      ).toBeVisible();
      await expect(recover).toHaveCount(0);
      expect(sourceReads).toHaveLength(priorReads);

      account = "adult-a";
      await page.goto("/products/child?child_id=child-b");
      await childA.click();
    } else {
      await page.reload();
    }
    await expect(failed).toBeVisible();
    await expect(retry).toHaveCount(0);
    await expect(recover).toBeEnabled();
    expect(retryPosts).toHaveLength(1);
    expect(successorReads).toBe(0);
    expect(new Set(sourceReads)).toEqual(new Set(["adult-a"]));
    await recover.click();
    await expect(
      page.getByRole("link", { name: "Читать готовую часть" }),
    ).toBeVisible();
    await expect(retry).toHaveCount(0);
    expect(retryPosts).toEqual([retryPosts[0], retryPosts[0]]);
    await expect(page).toHaveURL(/generation_id=successor-job$/);
    expect(successorReads).toBeGreaterThan(0);
    expect(state.creates).toEqual([]);
    expect(state.retryKeys).toEqual([]);
    expect(state.unhandled).toEqual([]);
  });
}

test("an eligible retry that loses the state race stops after one 409", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  const path = "**/api/v1/child/generations/raced-job";
  const retryKeys: string[] = [];
  await page.route(path, (route) =>
    route.fulfill({
      json: {
        generation_id: "raced-job",
        child_id: "child-a",
        operation: "full_report",
        status: "failed",
        report_id: null,
        source_report_id: null,
        error_code: "generation_attempts_exhausted",
        next_retry_at: null,
        can_retry: retryKeys.length === 0,
      },
    }),
  );
  await page.route(`${path}/retry`, (route) => {
    expect(route.request().method()).toBe("POST");
    retryKeys.push(route.request().headers()["idempotency-key"]);
    return route.fulfill({
      status: 409,
      json: { detail: "Child generation is not eligible for retry" },
    });
  });
  await page.goto("/products/child?child_id=child-a&generation_id=raced-job");
  const retry = page.getByRole("button", {
    name: "Повторить подготовку отчёта",
  });
  const recover = page.getByRole("button", {
    name: "Восстановить запрос повторной подготовки",
  });
  await expect(retry).toBeEnabled();
  expect(retryKeys).toEqual([]);
  await retry.click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Данные изменились" }),
  ).toBeVisible();
  await expect(retry).toHaveCount(0);
  await expect(recover).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByRole("link", { name: "Вернуться к подготовке" }),
  ).toBeVisible();
  await expect(retry).toHaveCount(0);
  await expect(recover).toHaveCount(0);
  expect(retryKeys).toEqual([expect.any(String)]);
  expect(state.creates).toEqual([]);
  expect(state.unhandled).toEqual([]);
});

for (const [label, fields] of [
  ["old saved failed generation", {}],
  ["full regeneration", { source_report_id: "report-a" }],
  ["narrative retry", { operation: "narrative_retry" }],
  [
    "post-publication narrative failure",
    { status: "narrative_failed", report_id: "report-a" },
  ],
] as const) {
  test(`ineligible generation has no ordinary retry: ${label}`, async ({
    page,
  }) => {
    const state = await mockE22Child(page);
    await page.route("**/api/v1/child/generations/ineligible-job", (route) =>
      route.fulfill({
        json: {
          generation_id: "ineligible-job",
          child_id: "child-a",
          operation: "full_report",
          status: "failed",
          report_id: null,
          source_report_id: null,
          error_code: "generation_attempts_exhausted",
          next_retry_at: null,
          can_retry: false,
          ...fields,
        },
      }),
    );
    await page.goto(
      "/products/child?child_id=child-a&generation_id=ineligible-job",
    );
    await expect(
      page.getByRole("link", { name: "Вернуться к подготовке" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Повторить подготовку отчёта" }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", {
        name: "Восстановить запрос повторной подготовки",
      }),
    ).toHaveCount(0);
    expect(state.creates).toEqual([]);
    expect(state.retryKeys).toEqual([]);
    expect(state.unhandled).toEqual([]);
  });
}

for (const outcome of ["accepted", "never-reached", "cancel"] as const) {
  test(`pre-edit submission recovery after ${outcome === "cancel" ? "cancel" : `save (${outcome})`}`, async ({
    page,
  }) => {
    const state = await mockE22Child(page);
    const posts: { key: string; body: unknown }[] = [];
    const acceptedJobs = new Map<string, string>();
    const polls: string[] = [];
    await page.route("**/api/v1/child/reports", (route) => {
      const request = route.request();
      const key = request.headers()["idempotency-key"];
      posts.push({ key, body: request.postDataJSON() });
      const first = posts.length === 1;
      if ((!first || outcome !== "never-reached") && !acceptedJobs.has(key)) {
        acceptedJobs.set(key, `correction-job-${posts.length}`);
      }
      if (first) return route.abort("connectionreset");
      return route.fulfill({
        status: 202,
        json: {
          generation_id: acceptedJobs.get(key),
          status: "queued",
          report_id: null,
          poll_after_ms: 100,
        },
      });
    });

    await page.route(
      "**/api/v1/child/generations/correction-job-*",
      (route) => {
        const id =
          new URL(route.request().url()).pathname.split("/").at(-1) ?? "";
        expect([...acceptedJobs.values()]).toContain(id);
        polls.push(id);
        return route.fulfill({
          json: {
            generation_id: id,
            child_id: "child-a",
            status: "ready",
            report_id: "report-a",
            source_report_id: null,
            operation: "full_report",
            error_code: null,
            next_retry_at: null,
            can_retry: false,
          },
        });
      },
    );

    await page.goto("/products/child?child_id=child-a");
    await page.getByRole("radio", { name: "Спокойная пауза рядом" }).check();
    await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
    await page.getByRole("button", { name: "Проверить ответы" }).click();
    const consent = page.getByRole("checkbox", { name: /Подтверждаю/ });
    const create = page.getByRole("button", {
      name: "Подтвердить и создать отчёт",
    });
    await consent.check();
    await create.click();
    await expect(
      page.getByRole("button", { name: "Восстановить отправку отчёта" }),
    ).toBeEnabled();
    expect(posts).toHaveLength(1);
    expect(acceptedJobs.size).toBe(outcome === "never-reached" ? 0 : 1);

    await page.getByRole("button", { name: "Изменить данные: Миша" }).click();
    const ready = page.getByRole("status").filter({ hasText: "Отчёт готов." });
    if (outcome === "cancel") {
      await page.getByRole("button", { name: "Отмена", exact: true }).click();
      await expect(ready).toBeVisible();
      expect(posts).toEqual([posts[0], posts[0]]);
      expect(acceptedJobs.size).toBe(1);
      expect(new Set(polls)).toEqual(new Set(["correction-job-1"]));
      expect(state.children[0].birth_time_confidence).toBe("unknown");
    } else {
      await page.getByLabel("Приблизительное время", { exact: true }).check();
      await page.getByLabel("Время рождения", { exact: true }).fill("12:30");
      await page
        .getByRole("button", { name: "Сохранить изменения: Миша" })
        .click();
      // The mock deliberately returns the same completed session after PATCH.
      await expect(consent).toBeEnabled();
      await expect(consent).not.toBeChecked();
      await expect(create).toBeDisabled();
      expect(state.children[0].birth_time_confidence).toBe("approximate");
      expect(posts).toHaveLength(1);
      expect(polls).toEqual([]);
      await page.reload();
      await expect(create).toBeDisabled();
      expect(posts).toHaveLength(1);

      await consent.check();
      await create.click();
      await expect(ready).toBeVisible();
      expect(posts).toHaveLength(2);
      expect(posts[1].key).not.toBe(posts[0].key);
      expect(posts[1].body).toEqual(posts[0].body);
      expect(acceptedJobs.size).toBe(outcome === "accepted" ? 2 : 1);
      expect(new Set(polls)).toEqual(new Set(["correction-job-2"]));
    }
    expect(state.completions).toBe(1);
    expect(state.unhandled).toEqual([]);
  });
}

test("child drafts resume independently and require review before completion", async ({
  page,
}) => {
  const state = await mockE22Child(page);
  await page.goto("/products/child");
  await expect(
    page.getByRole("heading", { name: "Ближе к ребёнку, бережнее к себе" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Выбрать Миша" }).focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Ваши наблюдения: Миша" }),
  ).toBeVisible();
  await page.getByRole("radio", { name: "Спокойная пауза рядом" }).focus();
  await page.keyboard.press("Space");
  await expect(
    page.getByRole("status").filter({ hasText: "Сохранено" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Выбрать Саша" }).click();
  await expect(
    page.getByRole("radio", { name: "Короткий разговор" }),
  ).toBeChecked();
  await page.getByRole("button", { name: "Выбрать Миша" }).click();
  await expect(
    page.getByRole("radio", { name: "Спокойная пауза рядом" }),
  ).toBeChecked();
  await page.getByRole("radio", { name: "Обсуждаем заранее" }).check();
  await expect(
    page.getByRole("status").filter({ hasText: "Сохранено" }),
  ).toBeVisible();
  await page.screenshot({
    path: test.info().outputPath("child-questionnaire-populated.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Проверить ответы" }).click();
  await expect(
    page.getByRole("heading", { name: "Проверьте перед отправкой: Миша" }),
  ).toBeVisible();
  expect(state.completions).toBe(0);
  await page.getByRole("checkbox", { name: /Подтверждаю/ }).check();
  await page
    .getByRole("button", { name: "Подтвердить и создать отчёт" })
    .click();
  await expect(
    page.getByRole("link", { name: "Читать готовую часть" }),
  ).toBeVisible();
  expect(state.creates).toEqual([
    {
      child_profile_id: "child-a",
      questionnaire_session_id: "session-child-a",
    },
  ]);
  expect(state.drafts["child-b"]).toEqual({ support: "talk" });
  expect(state.keys.every(Boolean)).toBe(true);
  expect(state.unhandled).toEqual([]);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
  const a11y = await new AxeBuilder({ page }).analyze();
  expect(
    a11y.violations.filter((v) =>
      ["serious", "critical"].includes(v.impact ?? ""),
    ),
  ).toEqual([]);
  await page.screenshot({
    path: test.info().outputPath("child-product.png"),
    fullPage: true,
  });
});
