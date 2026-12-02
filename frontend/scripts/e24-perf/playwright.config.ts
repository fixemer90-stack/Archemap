import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig, devices } from "@playwright/test";

const frontend = resolve(__dirname, "../..");
const port = 31424;
const origin = `http://127.0.0.1:${port}`;
const manifest = JSON.parse(
  readFileSync(resolve(frontend, ".next/routes-manifest.json"), "utf8"),
);
// Do not run even a local browser against a build that can proxy real APIs.
const rewrites = Object.values(manifest.rewrites).flat() as Array<{
  source: string;
  destination: string;
}>;
if (
  rewrites.length !== 1 ||
  rewrites[0].source !== "/api/:path*" ||
  rewrites[0].destination !== "http://127.0.0.1:1/api/:path*"
) {
  throw new Error(
    "Build with BACKEND_URL=http://127.0.0.1:1 before benchmarking",
  );
}

export default defineConfig({
  testDir: __dirname,
  testMatch: "baseline.spec.ts",
  outputDir: resolve(frontend, "test-results/e24-perf"),
  workers: 1,
  retries: 0,
  timeout: 300_000,
  reporter: "list",
  use: {
    ...devices["Pixel 7"],
    viewport: { width: 390, height: 844 },
    locale: "ru-RU",
    timezoneId: "UTC",
    colorScheme: "dark",
    reducedMotion: "reduce",
    serviceWorkers: "block",
    baseURL: origin,
  },
  webServer: {
    command: "node server.js",
    cwd: resolve(frontend, ".next/standalone"),
    env: {
      HOSTNAME: "127.0.0.1",
      PORT: String(port),
      NEXT_TELEMETRY_DISABLED: "1",
    },
    url: origin,
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
