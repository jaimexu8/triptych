import { expect, test } from "@playwright/test";

const ENTER = `/api/enter?t=${process.env.TRIPTYCH_E2E_TOKEN ?? ""}`;

test("My Drive browses without downloading and shows Drive thumbnails", async ({ page }) => {
  await page.goto(ENTER);
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "My Drive" }).click();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Google Drive" })).toBeVisible();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  const eiffel = page.getByRole("gridcell", { name: /eiffel\.png/ });
  await expect(eiffel.getByLabel("Cloud only")).toBeVisible();
  await expect(eiffel.locator("img")).toBeVisible();
  const loaded = await eiffel.locator("img").evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0);
  expect(loaded).toBe(true);
});
