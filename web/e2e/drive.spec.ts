import { expect, test } from "./fixtures";

test("Google Drive browses without downloading and shows Drive thumbnails", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByText("My Drive")).toHaveCount(0);
  const navButtons = await sidebar.getByRole("button").allInnerTexts();
  expect(navButtons.slice(0, 3)).toEqual(["Google Drive", "All files", "Recent"]);
  await expect(sidebar.getByRole("button", { name: "Local folders" })).toHaveCount(0);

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

  await page.request.post("/api/actions/undo");
  await page.request.post("/api/actions/undo");
});

test("tagging and starring Drive items syncs and updates the view", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Settings" }).click();
  await page.getByLabel("New tag name").fill("Postcard");
  await page.getByRole("button", { name: "Add tag" }).click();
  await page
    .getByRole("region", { name: "Tags" })
    .locator(".tag-group-head", { hasText: "Postcard" })
    .getByRole("button", { name: "Edit" })
    .click();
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

test("Drive trash displays image thumbnails and opens a preview modal", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: /eiffel\.png/ }).click();
  await page.keyboard.press("Delete");
  await expect(page.getByRole("gridcell", { name: /eiffel\.png/ })).toHaveCount(0);
  await expect(page.getByText(/waiting/)).toHaveCount(0, { timeout: 10_000 });

  await sidebar.getByRole("button", { name: "Drive trash" }).click();
  const card = page.locator("article.trash-card", { hasText: "eiffel.png" });
  await expect(card).toBeVisible();
  const thumb = card.locator("img");
  await expect(thumb).toBeVisible();
  await expect.poll(() => thumb.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);

  await card.getByRole("button", { name: "Preview eiffel.png" }).click();
  const modal = page.getByRole("dialog", { name: "eiffel.png" });
  await expect(modal).toBeVisible();
  const fullImg = modal.locator(".media-preview img");
  await expect(fullImg).toBeVisible();
  await expect.poll(() => fullImg.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);

  await modal.getByRole("button", { name: "Restore" }).click();
  await expect(modal).toHaveCount(0);
  await expect(page.getByText("Drive trash is empty")).toBeVisible();
});

test("Settings hides local folders, keeps Change passphrase closed on refresh, and serves app favicon", async ({ page, enter }) => {
  await enter();
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Local folders" })).toHaveCount(0);
  await expect(page.getByLabel("Current passphrase")).toHaveCount(0);

  await page.reload();
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByLabel("Current passphrase")).toHaveCount(0);

  await page.getByRole("button", { name: "Change passphrase" }).click();
  await expect(page.getByLabel("Current passphrase")).toBeVisible();
  await expect(page.getByLabel("New passphrase")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByLabel("Current passphrase")).toHaveCount(0);

  const iconHrefs = await page
    .locator('link[rel="icon"], link[rel="apple-touch-icon"]')
    .evaluateAll((links) => links.map((link) => link.getAttribute("href")));
  expect(iconHrefs).toEqual(["/favicon.ico", "/favicon.svg", "/apple-touch-icon.png"]);
  for (const [href, type] of [
    ["/favicon.ico", "image/"],
    ["/favicon.svg", "image/svg+xml"],
    ["/apple-touch-icon.png", "image/png"],
  ] as const) {
    const iconRes = await page.request.get(href);
    expect(iconRes.ok()).toBe(true);
    expect(iconRes.headers()["content-type"]).toContain(type);
  }
});

test("an expired Google sign-in says so and can be renewed without signing out", async ({ page, enter }) => {
  await page.route("**/api/drive", async (route) => {
    const response = await route.fetch();
    const status = (await response.json()) as Record<string, unknown>;
    await route.fulfill({ response, json: { ...status, waiting: 2, unsaved: ["trip.zip"], blocked_by: "sign_in" } });
  });
  await page.route("**/api/drive/oauth/restart", (route) =>
    route.fulfill({ json: { auth_url: "/?drive=connected" } }),
  );
  await enter();
  await expect(page.getByText("Google sign-in expired")).toBeVisible();
  await expect(page.getByText("Not on Drive: trip.zip")).toBeVisible();

  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  const bar = page.locator(".statusbar");
  await expect(bar.getByText("Sign in to Google Drive again in Settings, 2 waiting")).toBeVisible();
  await expect(bar.getByText("trip.zip isn't on Google Drive")).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("status-bar.png") });

  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Sign in again" }).click();
  await expect(page).toHaveURL(/drive=connected/);
});
