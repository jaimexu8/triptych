import { expect, test } from "./fixtures";

test("Duplicates view displays duplicate groups and bulk cleanup preview", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  const square = page.getByRole("gridcell", { name: "square.png", exact: true });
  await square.click();
  await page.keyboard.press("ControlOrMeta+c");
  await page.keyboard.press("ControlOrMeta+v");
  await expect(page.getByRole("gridcell", { name: "square copy.png", exact: true })).toBeVisible();

  try {
    await sidebar.getByRole("button", { name: "Duplicates" }).click();
    await expect(page.getByRole("heading", { name: "Duplicates" })).toBeVisible();

    await page.getByRole("button", { name: /Clean up all duplicates/ }).click();
    await expect(page.getByRole("heading", { name: "Bulk clean up duplicates" })).toBeVisible();

    const previewBtn = page.getByRole("button", { name: "Preview" });
    await expect(previewBtn).toBeVisible();
    await previewBtn.click();
    await expect(page.getByText(/Will trash [1-9]\d* duplicates/)).toBeVisible();
  } finally {
    await page.request.post("/api/actions/undo");
  }
});
