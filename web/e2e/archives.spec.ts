import { expect, test } from "./fixtures";

test.describe.serial("Zip archives", () => {
  test("Zip archive opens as a virtual folder with nested navigation and single-entry extraction", async ({
    page,
    enter,
  }) => {
    await enter();
    const sidebar = page.getByRole("navigation", { name: "Library" });
    await sidebar.getByRole("button", { name: "Google Drive" }).click();
    const tripsCell = page.getByRole("gridcell", { name: "Trips", exact: true });
    await tripsCell.dblclick();

    const zipTile = page.getByRole("gridcell", { name: "2019.zip", exact: true });
    await expect(zipTile).toBeVisible();
    await zipTile.dblclick();

    // The single top-level "inside" folder is unwrapped, so its files show at the archive root
    const archiveGrid = page.getByRole("grid", { name: "2019.zip" });
    await expect(archiveGrid).toBeVisible();
    await expect(archiveGrid.getByRole("gridcell", { name: "inside" })).toHaveCount(0);
    const photoTile = archiveGrid.getByRole("gridcell", { name: "photo_001.jpg" });
    const readmeTile = archiveGrid.getByRole("gridcell", { name: "readme.txt" });
    await expect(photoTile).toBeVisible();
    await expect(readmeTile).toBeVisible();

    const photoBox = await photoTile.boundingBox();
    const readmeBox = await readmeTile.boundingBox();
    expect(photoBox).not.toBeNull();
    expect(readmeBox).not.toBeNull();
    if (photoBox && readmeBox) {
      const overlapX = photoBox.x < readmeBox.x + readmeBox.width && readmeBox.x < photoBox.x + photoBox.width;
      const overlapY = photoBox.y < readmeBox.y + readmeBox.height && readmeBox.y < photoBox.y + photoBox.height;
      expect(overlapX && overlapY).toBe(false);
    }

    await photoTile.click();
    await expect(photoTile).toHaveAttribute("aria-selected", "true");
    await photoTile.dblclick();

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

  test("Selecting several zip archives offers Extract for all of them", async ({ page, enter }) => {
    await enter();
    await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
    await page.getByRole("gridcell", { name: "Trips", exact: true }).dblclick();

    const zip2019 = page.getByRole("gridcell", { name: "2019.zip", exact: true });
    const zip2018 = page.getByRole("gridcell", { name: "2018.zip", exact: true });
    const extractBtn = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /^Extract\s*E$/ });

    await zip2019.click();
    await zip2018.click({ modifiers: ["ControlOrMeta"] });
    await expect(extractBtn).toBeVisible();

    await page.getByRole("gridcell", { name: "2024", exact: true }).click({ modifiers: ["ControlOrMeta"] });
    await expect(extractBtn).toHaveCount(0);
    await page.getByRole("gridcell", { name: "2024", exact: true }).click({ modifiers: ["ControlOrMeta"] });
    await expect(extractBtn).toBeVisible();

    await extractBtn.click();
    await expect(page.locator(".toast").filter({ hasText: "Extracted 2 files from 2 archives" })).toBeVisible();
    const modal = page.locator(".modal-backdrop");
    await expect(modal.getByRole("heading", { name: "Move archives to trash?" })).toBeVisible();
    await modal.getByRole("button", { name: "Cancel" }).click();
    await expect(zip2019).toBeVisible();
    await expect(zip2018).toBeVisible();
  });

  test("Zip archive displays preview popover on hover and extracts with trash prompt", async ({ page, enter }) => {
    await enter();
    const sidebar = page.getByRole("navigation", { name: "Library" });
    await sidebar.getByRole("button", { name: "Google Drive" }).click();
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
    const extractBtn = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /^Extract\s*E$/ });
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

    // The zip's single wrapping folder is not recreated inside the extracted folder
    await page.getByRole("gridcell", { name: "2019", exact: true }).dblclick();
    await expect(page.getByRole("gridcell", { name: "photo_001.jpg", exact: true })).toBeVisible();
    await expect(page.getByRole("gridcell", { name: "inside", exact: true })).toHaveCount(0);

    // Restore 2019.zip so subsequent tests in this worker still see it
    await page.request.post("/api/actions/undo");
  });

  test("Extract + archive extracts a zip and moves it to the Drive Archive", async ({ page, enter }) => {
    await enter();
    await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
    await page.getByRole("gridcell", { name: "Trips", exact: true }).dblclick();

    const zip2018 = page.getByRole("gridcell", { name: "2018.zip", exact: true });
    await zip2018.click();
    await page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Extract \+ archive/ }).click();

    await expect(
      page.locator(".toast").filter({ hasText: "Extracted 1 file into 2018 and archived the zip" }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(zip2018).toHaveCount(0);
    await expect(page.locator(".modal-backdrop")).toHaveCount(0);

    await page.getByRole("gridcell", { name: "2018", exact: true }).dblclick();
    await expect(page.getByRole("gridcell", { name: "photo_2018.jpg", exact: true })).toBeVisible();
  });
});
