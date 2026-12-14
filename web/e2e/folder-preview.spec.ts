import { expect, test } from "./fixtures";

const library = (page: import("@playwright/test").Page) => page.getByRole("navigation", { name: "Library" });

test("hovering a local folder previews its contents", async ({ page, enter }) => {
  await enter();
  await library(page).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).hover();
  const popover = page.getByRole("tooltip");
  await expect(popover).toContainText(/\d+ images?/);
  await expect(popover.locator("img").first()).toBeVisible();
});

test("hovering a Google Drive folder previews its contents", async ({ page, enter }) => {
  await enter();
  await library(page).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).hover();
  const popover = page.getByRole("tooltip");
  await expect(popover).toContainText(/\d+ images?/);
  await expect(popover.locator("img").first()).toBeVisible();
});
