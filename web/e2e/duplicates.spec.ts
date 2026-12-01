import { expect, test } from "./fixtures";

test("Duplicates view displays duplicate groups and bulk cleanup preview", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Duplicates" }).click();
  await expect(page.getByRole("heading", { name: "Duplicates" })).toBeVisible();

  // If there are duplicate groups, test bulk panel
  const bulkBtn = page.getByRole("button", { name: /Clean up all duplicates/ });
  if (await bulkBtn.isVisible()) {
    await bulkBtn.click();
    await expect(page.getByRole("heading", { name: "Bulk clean up duplicates" })).toBeVisible();

    const previewBtn = page.getByRole("button", { name: "Preview" });
    await expect(previewBtn).toBeVisible();
    await previewBtn.click();
    await expect(page.getByText(/Will trash \d+ duplicates/)).toBeVisible();
  }
});
