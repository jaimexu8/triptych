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

test("renaming and moving a Drive file updates at once and syncs in the background", async ({ page }) => {
  await page.goto(ENTER);
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "My Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: /cafe\.gif/ }).click();
  await page.keyboard.press("F2");
  await page.keyboard.type("bistro");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("gridcell", { name: /bistro\.gif/ })).toBeVisible();
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });

  await page.keyboard.press("m");
  const picker = page.getByRole("dialog", { name: "Move" });
  await picker.getByPlaceholder("Search destination folders…").fill("Family");
  await picker.getByRole("option", { name: /^Family\s*My Drive\/Family$/ }).click();
  await picker.getByRole("button", { name: "Move here" }).click();
  await expect(page.getByRole("gridcell", { name: /bistro\.gif/ })).toHaveCount(0);
  await page.getByLabel("Path").getByRole("button", { name: "My Drive" }).click();
  await page.getByRole("gridcell", { name: "Family", exact: true }).dblclick();
  await expect(page.getByRole("gridcell", { name: /bistro\.gif/ })).toBeVisible();
  await expect(page.getByText(/not applied/)).toHaveCount(0);
});

test("tagging and starring Drive items syncs and updates the view", async ({ page }) => {
  await page.goto(ENTER);
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "My Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  const eiffel = page.getByRole("gridcell", { name: /eiffel\.png/ });
  await eiffel.click();
  await page.keyboard.press("i");
  const starButton = page.getByRole("button", { name: "★I" });
  await expect(starButton).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("1");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });

  // Untag and unstar to restore state for other tests
  await page.keyboard.press("1");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });
  await page.keyboard.press("i");
  await expect(starButton).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });
});
