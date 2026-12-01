import { test as base } from "@playwright/test";
import { TOKEN_ENV } from "./servers";

export { expect, type Page } from "@playwright/test";

export const test = base.extend<{ enter: () => Promise<void> }>({
  enter: async ({ page }, provide) => {
    await provide(async () => {
      await page.goto(`/api/enter?t=${process.env[TOKEN_ENV] ?? ""}`);
    });
  },
});
