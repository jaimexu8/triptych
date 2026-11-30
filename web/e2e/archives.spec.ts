import { expect, test } from "@playwright/test";

const ENTER = `/api/enter?t=${process.env.TRIPTYCH_E2E_TOKEN ?? ""}`;

test("Zip archive displays preview popover on hover and extracts with trash prompt", async ({ page }) => {
  await page.goto(ENTER);
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "library" }).click();
  const tripsCell = page.getByRole("gridcell", { name: "Trips", exact: true });
  await tripsCell.dblclick();

  const zipTile = page.getByRole("gridcell", { name: "2019.zip", exact: true });
  await expect(zipTile).toBeVisible();

  // Hover over zip tile to display zip popover
  await zipTile.hover();
  const popover = page.locator(".zip-popover");
  await expect(popover).toBeVisible();
  await expect(popover.getByText(/1 image/)).toBeVisible();

  // Select the zip tile
  await zipTile.click();

  // Extract button in hotbar should be visible
  const extractBtn = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Extract/ });
  await expect(extractBtn).toBeVisible();

  // Click extract
  await extractBtn.click();

  // Toast should confirm extraction
  await expect(page.locator(".toast").filter({ hasText: /Extracted 1 file into 2019/ })).toBeVisible();

  // Confirm modal to trash archive should appear
  const modal = page.locator(".modal-backdrop");
  await expect(modal).toBeVisible();
  await expect(modal.getByRole("heading", { name: "Move archive to trash?" })).toBeVisible();

  // Confirm moving to trash
  await modal.getByRole("button", { name: "Move to trash" }).click();
  await expect(page.locator(".toast").filter({ hasText: /Moved 1 item to trash/ })).toBeVisible();
});
