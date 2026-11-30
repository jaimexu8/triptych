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

test("a Drive image opens full size in the viewer", async ({ page }) => {
  await page.goto(ENTER);
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "My Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: /eiffel\.png/ }).dblclick();
  const image = page.locator(".focus-stage img, .focus img").first();
  await expect(image).toBeVisible();
  await expect
    .poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0))
    .toBe(true);
});
