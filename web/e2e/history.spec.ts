import { expect, test } from "./fixtures";

test("browser back and forward navigation steps through folders and focus view", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  await expect(sidebar.getByRole("button", { name: "Google Drive" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("gridcell", { name: "Trips", exact: true })).toBeVisible();

  await page.getByRole("gridcell", { name: "Trips", exact: true }).dblclick();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Trips" })).toBeVisible();

  const yearFolder = page.getByRole("gridcell", { name: "2024", exact: true });
  await expect(yearFolder).toBeVisible();
  await yearFolder.dblclick();
  await expect(page.getByLabel("Path").getByRole("button", { name: "2024" })).toBeVisible();

  const firstMedia = page.getByRole("gridcell").first();
  await expect(firstMedia).toBeVisible();
  await firstMedia.dblclick();
  await expect(page.locator(".focus")).toBeVisible();

  // Back exits FocusView, then steps up through 2024 -> Trips -> Google Drive -> Settings
  await page.goBack();
  await expect(page.locator(".focus")).toBeHidden();
  await expect(page.getByLabel("Path").getByRole("button", { name: "2024" })).toBeVisible();

  await page.goBack();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Trips" })).toBeVisible();
  await expect(page.getByLabel("Path").getByRole("button", { name: "2024" })).toBeHidden();

  await page.goBack();
  await expect(page.getByRole("gridcell", { name: "Trips", exact: true })).toBeVisible();
  await expect(sidebar.getByRole("button", { name: "Google Drive" })).toHaveAttribute("aria-current", "page");

  await page.goBack();
  await expect(sidebar.getByRole("button", { name: "Settings" })).toHaveAttribute("aria-current", "page");

  // Forward steps back into Google Drive -> Trips -> 2024 -> FocusView
  await page.goForward();
  await expect(page.getByRole("gridcell", { name: "Trips", exact: true })).toBeVisible();

  await page.goForward();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Trips" })).toBeVisible();

  await page.goForward();
  await expect(page.getByLabel("Path").getByRole("button", { name: "2024" })).toBeVisible();

  await page.goForward();
  await expect(page.locator(".focus")).toBeVisible();
});
