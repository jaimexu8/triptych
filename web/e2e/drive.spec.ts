import { expect, test } from "./fixtures";

test("Google Drive browses without downloading and shows Drive thumbnails", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByText("My Drive")).toHaveCount(0);
  const navButtons = await sidebar.getByRole("button").allInnerTexts();
  expect(navButtons.slice(0, 3)).toEqual(["Google Drive", "All files", "Local folders"]);

  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  await expect(sidebar.getByRole("button", { name: "Google Drive" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("gridcell", { name: "Paris", exact: true })).toBeVisible();
  const path = page.getByLabel("Path");
  await expect(path.getByRole("button", { name: "Google Drive" })).toBeVisible();
  await expect(path.getByRole("button", { name: "My Drive" })).toHaveCount(0);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  const eiffel = page.getByRole("gridcell", { name: /eiffel\.png/ });
  await expect(eiffel.getByLabel("Cloud only")).toBeVisible();
  const thumb = eiffel.locator("img");
  await expect(thumb).toBeVisible();
  await expect.poll(() => thumb.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
});

test("a Drive image opens full size in the viewer", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: /eiffel\.png/ }).dblclick();
  const image = page.locator(".focus-stage img, .focus img").first();
  await expect(image).toBeVisible();
  await expect
    .poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0))
    .toBe(true);
});

test("renaming and moving a Drive file updates at once and syncs in the background", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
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
  await page.getByLabel("Path").getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Family", exact: true }).dblclick();
  await expect(page.getByRole("gridcell", { name: /bistro\.gif/ })).toBeVisible();
  await expect(page.getByText(/not applied/)).toHaveCount(0);
});

test("tagging and starring Drive items syncs and updates the view", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Settings" }).click();
  await page.getByLabel("New tag name").fill("Postcard");
  await page.getByRole("button", { name: "Add tag" }).click();
  await page.getByRole("region", { name: "Tags" }).getByRole("button", { name: /^Postcard/ }).click();
  await page.getByLabel("Pinned slot").selectOption("2");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved tag Postcard");

  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: /eiffel\.png/ }).click();
  await page.keyboard.press("f");
  const starButton = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: "Favorite" });
  await expect(starButton).toHaveAttribute("aria-pressed", "true");
  const chip = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Postcard/ });
  await page.keyboard.press("2");
  await expect(page.locator(".toast").filter({ hasText: "Tagged Postcard" })).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });

  await page.keyboard.press("2");
  await expect(chip).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });
  await page.keyboard.press("f");
  await expect(starButton).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });
});

test("Google Drive settings section displays storage breakdown and updates cache limits", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Google Drive" })).toBeVisible();
  await expect(page.getByText("Storage breakdown")).toBeVisible();

  const cacheSelect = page.getByRole("combobox", { name: "Cache limit" });
  await expect(cacheSelect).toBeVisible();
  await cacheSelect.selectOption("1073741824");
  await expect(cacheSelect).toHaveValue("1073741824");

  const offlineToggle = page.getByRole("checkbox", { name: "Prepare favorite previews" });
  await expect(offlineToggle).toBeVisible();
  await offlineToggle.check();
  await expect(offlineToggle).toBeChecked();
  await offlineToggle.uncheck();
  await expect(offlineToggle).not.toBeChecked();

  const freeButton = page.getByRole("button", { name: "Free up space" });
  await expect(freeButton).toBeVisible();
  await freeButton.click();
  await expect(page.getByText(/Freed \d+ cached files/)).toBeVisible();
});
