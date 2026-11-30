import { randomUUID } from "node:crypto";
import { defineConfig } from "@playwright/test";

const PORT = 8766;
process.env.TRIPTYCH_E2E_TOKEN ??= randomUUID();

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 30_000,
  reporter: "line",
  use: {
    baseURL: `http://127.0.0.1:${String(PORT)}`,
    channel: "chrome",
    headless: true,
    screenshot: "only-on-failure",
  },
  webServer: {
    command: `npx vite build --outDir e2e/.dist --emptyOutDir --logLevel warn && uv run --project .. python -m triptych.devtools.e2e --web-dist e2e/.dist --port ${String(PORT)} --token ${process.env.TRIPTYCH_E2E_TOKEN}`,
    url: `http://127.0.0.1:${String(PORT)}/api/session`,
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
