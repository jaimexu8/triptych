import { randomUUID } from "node:crypto";
import { defineConfig } from "@playwright/test";
import { TOKEN_ENV, workerBaseURL } from "./e2e/servers";

process.env[TOKEN_ENV] ??= randomUUID();

export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 3,
  timeout: 30_000,
  reporter: "line",
  use: {
    baseURL: workerBaseURL(),
    ...(process.env.CI ? {} : { channel: "chrome" }),
    headless: true,
    screenshot: "only-on-failure",
  },
});
