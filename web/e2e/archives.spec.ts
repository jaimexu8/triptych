import { expect, test } from "./fixtures";

test.describe.serial("Zip archives", () => {
  test("Zip archive opens as a virtual folder with nested navigation and single-entry extraction", async ({
    page,
    enter,
  }) => {
    await enter();
    const sidebar = page.getByRole("navigation", { name: "Library" });
    await sidebar.getByRole("button", { name: "library" }).click();
    const tripsCell = page.getByRole("gridcell", { name: "Trips", exact: true });
    await tripsCell.dblclick();

    const zipTile = page.getByRole("gridcell", { name: "2019.zip", exact: true });
    await expect(zipTile).toBeVisible();
    await zipTile.dblclick();

    // Virtual folder shows nested "inside" directory inside 2019.zip
    const archiveGrid = page.getByRole("grid", { name: "2019.zip" });
    await expect(archiveGrid).toBeVisible();
    const insideFolder = archiveGrid.getByRole("gridcell", { name: /inside/ });
    await expect(insideFolder).toBeVisible();
    await insideFolder.click();

    // Inside subfolder, photo_001.jpg is visible and opens in the read-only viewer
    const photoTile = archiveGrid.getByRole("gridcell", { name: "photo_001.jpg" });
    await expect(photoTile).toBeVisible();
    await photoTile.click();

    const extractOneBtn = page.getByRole("toolbar", { name: "Archive item actions" }).getByRole("button", {
      name: "Extract this item",
    });
    await expect(extractOneBtn).toBeVisible();
    await extractOneBtn.click();
    await expect(page.locator(".toast").filter({ hasText: /Extracted photo_001\.jpg/ })).toBeVisible();

    // Navigate back to Trips via breadcrumb
    await page.getByRole("navigation", { name: "Archive path" }).getByRole("button", { name: "Trips" }).click();
    await expect(page.getByRole("gridcell", { name: "photo_001.jpg", exact: true })).toBeVisible();
  });

  test("Zip archive displays preview popover on hover and extracts with trash prompt", async ({ page, enter }) => {
    await enter();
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
});
