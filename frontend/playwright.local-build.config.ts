import { defineConfig } from "@playwright/test";

import config from "./playwright.config";

const baseURL = process.env.PLAYWRIGHT_BASE_URL;
if (!baseURL || !/^http:\/\/127\.0\.0\.1:\d+$/.test(baseURL)) {
  throw new Error(
    "Set PLAYWRIGHT_BASE_URL to http://127.0.0.1:<port> for the local build",
  );
}

export default defineConfig({ ...config, webServer: undefined });
