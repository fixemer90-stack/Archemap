import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { cpus, platform, release } from "node:os";
import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";

import { mockThemeMatrixApi } from "../../tests/e2e/support/mock-theme";

const frontend = resolve(__dirname, "../..");
const profile = {
  runs: 5,
  observationMs: 10_000,
  cpuSlowdown: 4,
  latencyMs: 150,
  downloadBps: 1_600_000 / 8,
  uploadBps: 750_000 / 8,
};

const cases = [
  { key: "landing", path: "/", ready: landingReady },
  { key: "dashboard", path: "/dashboard", ready: dashboardReady },
  { key: "self", path: "/report/v2/profile-1", ready: reportReady },
];

async function landingReady(page: Page) {
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Регистрация", exact: true }),
  ).toBeVisible();
}

async function dashboardReady(page: Page) {
  await expect(
    page.getByRole("heading", { name: "Алина, ваша карта рядом" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Открыть отчёт" }),
  ).toHaveAttribute("href", /profile-1/);
  await expect(
    page.getByRole("heading", { name: "Plus активен", exact: true }),
  ).toBeVisible();
}

async function reportReady(page: Page) {
  await expect(
    page.getByRole("heading", { name: "Здравствуйте, Алина", level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Ваш внутренний рисунок", exact: true }),
  ).toBeVisible();
  await expect(
    page.locator('[data-chart-fill="balance"]').first(),
  ).toBeVisible();
}

function instrument() {
  type Lcp = PerformanceEntry & { element: Element | null; size: number };
  type LayoutShift = PerformanceEntry & {
    value: number;
    hadRecentInput: boolean;
  };
  const lcps: Lcp[] = [];
  const shifts: LayoutShift[] = [];
  const lcp = new PerformanceObserver((list) =>
    lcps.push(...(list.getEntries() as Lcp[])),
  );
  const cls = new PerformanceObserver((list) =>
    shifts.push(...(list.getEntries() as LayoutShift[])),
  );
  lcp.observe({ type: "largest-contentful-paint", buffered: true });
  cls.observe({ type: "layout-shift", buffered: true });
  performance.setResourceTimingBufferSize(2000);

  Object.defineProperty(globalThis, "__e24PerfRead", {
    value: (cutoff: number) => {
      lcps.push(...(lcp.takeRecords() as Lcp[]));
      shifts.push(...(cls.takeRecords() as LayoutShift[]));
      const last = lcps.filter(({ startTime }) => startTime <= cutoff).at(-1);
      let clsMax = 0;
      let sum = 0;
      let first = -Infinity;
      let previous = -Infinity;
      for (const shift of shifts) {
        if (shift.hadRecentInput || shift.startTime > cutoff) continue;
        if (
          shift.startTime - previous >= 1000 ||
          shift.startTime - first >= 5000
        ) {
          first = shift.startTime;
          sum = 0;
        }
        previous = shift.startTime;
        sum += shift.value;
        clsMax = Math.max(clsMax, sum);
      }
      const resources = (
        performance.getEntriesByType("resource") as PerformanceResourceTiming[]
      )
        .filter(
          (entry) =>
            new URL(entry.name).origin === location.origin &&
            entry.responseEnd <= cutoff,
        )
        .map((entry) => {
          const url = new URL(entry.name);
          return {
            path: url.pathname,
            type: entry.initiatorType,
            startMs: Math.round(entry.startTime),
            endMs: Math.round(entry.responseEnd),
            encodedBytes: entry.encodedBodySize,
            transferBytes: entry.transferSize,
          };
        });
      return {
        lcpMs: last?.startTime ?? null,
        lcpTag: last?.element?.tagName ?? null,
        cls: clsMax,
        resources,
      };
    },
  });
}

type Metrics = {
  lcpMs: number | null;
  lcpTag: string | null;
  cls: number;
  resources: {
    path: string;
    type: string;
    startMs: number;
    endMs: number;
    encodedBytes: number;
    transferBytes: number;
  }[];
};

type Sample = Omit<Metrics, "lcpMs"> & {
  run: number;
  route: string;
  lcpMs: number;
  readyMs: number;
  initialJsEncodedBytes: number;
  externalBlocked: string[];
};

function median(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  return (
    (sorted[Math.floor((sorted.length - 1) / 2)] +
      sorted[Math.floor(sorted.length / 2)]) /
    2
  );
}

test("E24 production fixture: five cold navigations per route", async ({
  browser,
  baseURL,
}, testInfo) => {
  const samples: Sample[] = [];
  const origin = new URL(baseURL!).origin;
  for (let run = 1; run <= profile.runs; run++) {
    for (const scenario of cases) {
      await test.step(`${run}: ${scenario.key}`, async () => {
        const context = await browser.newContext(testInfo.project.use);
        try {
          const failures: string[] = [];
          const externalBlocked = new Set<string>();
          // Page fixture routes take precedence. Context router is the deny-by-default fallback for APIs.
          await context.route("**/*", (route) => {
            const url = new URL(route.request().url());
            if (url.origin !== origin) {
              externalBlocked.add(url.origin);
              return route.abort();
            }
            if (url.pathname === "/api" || url.pathname.startsWith("/api/")) {
              failures.push(`Unmocked API: ${url.pathname}`);
              return route.abort();
            }
            return route.continue();
          });
          const page = await context.newPage();
          page.on("pageerror", (error) => failures.push(error.message));
          page.on("response", (response) => {
            const url = new URL(response.url());
            if (url.origin === origin && response.status() >= 400) {
              failures.push(`${response.status()} ${url.pathname}`);
            }
          });
          await mockThemeMatrixApi(page);
          await page.addInitScript(instrument);
          const cdp = await context.newCDPSession(page);
          await cdp.send("Network.enable");
          await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
          await cdp.send("Network.emulateNetworkConditions", {
            offline: false,
            latency: profile.latencyMs,
            downloadThroughput: profile.downloadBps,
            uploadThroughput: profile.uploadBps,
            connectionType: "cellular4g",
          });
          await cdp.send("Emulation.setCPUThrottlingRate", {
            rate: profile.cpuSlowdown,
          });

          const response = await page.goto(scenario.path, {
            waitUntil: "domcontentloaded",
          });
          expect(response?.status()).toBe(200);
          await scenario.ready(page);
          expect(page.url()).toBe(`${origin}${scenario.path}`);
          const readyMs = await page.evaluate(() => performance.now());
          expect(
            readyMs,
            "fixture must render within the observation window",
          ).toBeLessThan(profile.observationMs);
          const metrics = await page.evaluate(async (cutoff) => {
            await new Promise((resolve) =>
              setTimeout(resolve, Math.max(0, cutoff - performance.now())),
            );
            const read = (
              globalThis as typeof globalThis & {
                __e24PerfRead: (cutoff: number) => Metrics;
              }
            ).__e24PerfRead;
            return read(cutoff);
          }, profile.observationMs);
          expect(failures).toEqual([]);
          const { lcpMs } = metrics;
          if (lcpMs === null || lcpMs <= 0)
            throw new Error("No measured LCP candidate");
          const initialJsEncodedBytes = metrics.resources
            .filter(({ path }) => path.endsWith(".js"))
            .reduce((bytes, resource) => bytes + resource.encodedBytes, 0);
          expect(
            initialJsEncodedBytes,
            "production chunks must load during the sample",
          ).toBeGreaterThan(0);
          if (run === 1)
            await page.screenshot({
              path: testInfo.outputPath(`${scenario.key}.png`),
            });
          samples.push({
            ...metrics,
            lcpMs,
            run,
            route: scenario.key,
            readyMs: Math.round(readyMs),
            initialJsEncodedBytes,
            externalBlocked: [...externalBlocked].sort(),
          });
        } finally {
          await context.close();
        }
      });
    }
  }
  const summary = Object.fromEntries(
    cases.map(({ key, path }) => {
      const runs = samples.filter((sample) => sample.route === key);
      expect(runs).toHaveLength(profile.runs);
      return [
        key,
        {
          path,
          runs: runs.length,
          lcpMs: median(runs.map((sample) => sample.lcpMs)),
          cls: median(runs.map((sample) => sample.cls)),
          initialJsEncodedBytes: median(
            runs.map((sample) => sample.initialJsEncodedBytes),
          ),
        },
      ];
    }),
  );
  const result = {
    measuredAt: new Date().toISOString(),
    gitHead: execFileSync("git", ["rev-parse", "HEAD"], {
      cwd: frontend,
      encoding: "utf8",
    }).trim(),
    buildId: readFileSync(resolve(frontend, ".next/BUILD_ID"), "utf8").trim(),
    environment: {
      node: process.version,
      browser: browser.version(),
      platform: platform(),
      kernel: release(),
      cpu: cpus()[0]?.model,
      logicalCpus: cpus().length,
    },
    profile,
    viewport: testInfo.project.use.viewport,
    summary,
    samples,
  };
  writeFileSync(
    testInfo.outputPath("measurements.json"),
    `${JSON.stringify(result, null, 2)}\n`,
  );
  console.log(JSON.stringify(summary, null, 2));
});
