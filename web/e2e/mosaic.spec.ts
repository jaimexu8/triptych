import { expect, type Page, test } from "./fixtures";

function tile(page: Page, name: string) {
  return page.getByRole("gridcell", { name, exact: true });
}

test("folders with at least four media show a 2x2 mosaic of their contents", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  const paris = tile(page, "Paris").getByTestId("mosaic");
  await expect(paris.locator("img")).toHaveCount(4, { timeout: 15_000 });
  await expect
    .poll(() => paris.locator("img").evaluateAll((imgs) => imgs.every((i) => (i as HTMLImageElement).naturalWidth > 0)))
    .toBe(true);
  await expect(tile(page, "Family").getByTestId("mosaic").locator("img")).toHaveCount(4, { timeout: 15_000 });

  await tile(page, "Family").dblclick();
  await expect(tile(page, "Alice")).toBeVisible();
  await expect(tile(page, "Alice").getByTestId("mosaic")).toHaveCount(0);
});

test("zips with fewer than four images keep the plain zip tile", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await tile(page, "Trips").dblclick();
  await expect(tile(page, "2019.zip")).toBeVisible();
  await expect(tile(page, "2019.zip").getByTestId("mosaic")).toHaveCount(0);
  await expect(tile(page, "2023").getByTestId("mosaic").locator("img")).toHaveCount(4, { timeout: 15_000 });
});
