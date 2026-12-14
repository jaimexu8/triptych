import { expect, type Page, test } from "./fixtures";

async function openFolder(page: Page, enter: () => Promise<void>, ...path: string[]) {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  for (const name of path) {
    await page.getByRole("gridcell", { name, exact: true }).dblclick();
    await expect(page.getByLabel("Path").getByRole("button", { name, exact: true })).toBeVisible();
  }
}

function tile(page: Page, name: string) {
  return page.getByRole("gridcell", { name, exact: true });
}

function toast(page: Page, text: string | RegExp) {
  return page.locator(".toast").filter({ hasText: text });
}

async function openSettings(page: Page) {
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Settings" }).click();
}

test("a pinned tag toggles with its number key and undoes with Ctrl+Z", async ({ page, enter }) => {
  await enter();
  await openSettings(page);
  await page.getByLabel("New tag name").fill("Keep");
  await page.getByRole("button", { name: "Add tag" }).click();
  await page.getByRole("region", { name: "Tags" }).getByRole("button", { name: /^Keep/ }).dblclick();
  await page.getByLabel("Pinned slot").selectOption("1");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved tag Keep");

  await openFolder(page, enter, "Paris");
  await tile(page, "eiffel.png").click();
  const chip = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Keep/ });
  await page.keyboard.press("1");
  await expect(toast(page, "Tagged Keep")).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "true");

  await tile(page, "louvre.webp").click({ modifiers: ["ControlOrMeta"] });
  await expect(chip).toHaveAttribute("aria-pressed", "mixed");
  await page.keyboard.press("1");
  await expect(chip).toHaveAttribute("aria-pressed", "true");

  await page.keyboard.press("ControlOrMeta+z");
  await expect(toast(page, "Undone: Tag 1 item")).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "mixed");
  await page.keyboard.press("ControlOrMeta+z");
  await expect(chip).toHaveAttribute("aria-pressed", "false");
});

test("select all then Delete asks once, and undo brings everything back", async ({ page, enter }) => {
  await openFolder(page, enter, "Trips", "2023");
  await expect(page.getByRole("gridcell")).toHaveCount(12);
  await tile(page, "beach_1.jpg").click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.press("Delete");
  const dialog = page.getByRole("alertdialog", { name: "Move to trash?" });
  await expect(dialog).toContainText("12 items");
  await dialog.getByRole("button", { name: "Move to trash" }).click();
  await expect(page.getByText("This folder is empty.")).toBeVisible();

  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByRole("gridcell")).toHaveCount(12);
});

test("copy and paste puts a copy in another folder", async ({ page, enter }) => {
  await openFolder(page, enter, "Paris");
  await tile(page, "eiffel.png").click();
  await page.keyboard.press("ControlOrMeta+c");
  await page.getByLabel("Path").getByRole("button", { name: "Google Drive" }).click();
  await tile(page, "Family").dblclick();
  await page.keyboard.press("ControlOrMeta+v");
  await expect(toast(page, "Copied 1 item")).toBeVisible();
  await expect(tile(page, "eiffel.png")).toBeVisible();

  await page.keyboard.press("ControlOrMeta+z");
  await expect(tile(page, "eiffel.png")).toHaveCount(0);
});

test("dragging a file onto a folder moves it there", async ({ page, enter }) => {
  await openFolder(page, enter);
  await tile(page, "square.png").dragTo(tile(page, "Paris"));
  await expect(toast(page, "Moved 1 item")).toBeVisible();
  await expect(tile(page, "square.png")).toHaveCount(0);
  await tile(page, "Paris").dblclick();
  await expect(tile(page, "square.png")).toBeVisible();

  await page.keyboard.press("ControlOrMeta+z");
  await expect(tile(page, "square.png")).toHaveCount(0);
});

test("batch rename previews the new names and applies them", async ({ page, enter }) => {
  await openFolder(page, enter, "Trips", "2024");
  await tile(page, "img1.jpg").click();
  await tile(page, "img2.jpg").click({ modifiers: ["ControlOrMeta"] });
  await page.keyboard.press("F2");
  await page.getByPlaceholder(/vacation/).fill("trip_{n:02}");
  await expect(page.getByRole("cell", { name: "trip_02.jpg" })).toBeVisible();
  await page.getByRole("button", { name: "Apply rename" }).click();
  await expect(tile(page, "trip_01.jpg")).toBeVisible();
  await expect(tile(page, "trip_02.jpg")).toBeVisible();

  await page.keyboard.press("ControlOrMeta+z");
  await expect(tile(page, "img1.jpg")).toBeVisible();
});

test("rename keeps the extension and shows why a name is refused", async ({ page, enter }) => {
  await openFolder(page, enter, "Trips", "2023");
  await tile(page, "beach_1.jpg").click();
  await page.keyboard.press("F2");
  await page.keyboard.type("beach_2");
  await page.keyboard.press("Enter");
  await expect(page.getByText(/already exists/)).toBeVisible();

  await page.getByLabel("New name").fill("sunset.jpg");
  await page.keyboard.press("Enter");
  await expect(tile(page, "sunset.jpg")).toBeVisible();
  await page.keyboard.press("ControlOrMeta+z");
  await expect(tile(page, "beach_1.jpg")).toBeVisible();
});

test("T opens the tag picker, ? shows the hotkeys and / focuses search", async ({ page, enter }) => {
  await openFolder(page, enter, "Paris");
  await tile(page, "cafe.gif").click();
  await page.keyboard.press("t");
  await expect(page.getByPlaceholder("Search or add tag")).toBeFocused();
  await page.keyboard.press("Escape");
  await page.keyboard.press("?");
  const sheet = page.getByRole("dialog", { name: "Hotkeys" });
  await expect(sheet.getByRole("cell", { name: "Undo", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await page.keyboard.press("/");
  await expect(page.getByPlaceholder("Search", { exact: true })).toBeFocused();
});

test("a remapped hotkey runs its action", async ({ page, enter }) => {
  await enter();
  await openSettings(page);
  const row = page.getByRole("row", { name: /^Trash/ });
  await row.getByRole("button", { name: "Change" }).click();
  await page.keyboard.press("x");
  await expect(row.locator("kbd")).toHaveText(["X"]);

  await openFolder(page, enter, "Family", "Bob");
  await tile(page, "hike.jpg").click();
  await page.keyboard.press("x");
  await expect(toast(page, "Moved 1 item to trash")).toBeVisible();
  await page.keyboard.press("ControlOrMeta+z");
  await expect(tile(page, "hike.jpg")).toBeVisible();

  await openSettings(page);
  await page.getByRole("button", { name: "Reset all hotkeys" }).click();
  await expect(row.locator("kbd")).toHaveText(["Delete", "Backspace", /Backspace/]);
});

test("marking a folder Favorite lists it and covers the files inside it", async ({ page, enter }) => {
  await openFolder(page, enter);
  await tile(page, "Family").click();
  await page.keyboard.press("f");
  await expect(toast(page, "Added 1 item to favorites")).toBeVisible();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Favorites" }).click();
  await expect(tile(page, "Family")).toBeVisible();
  await expect(tile(page, "birthday.jpg")).toBeVisible();
  await expect(tile(page, "hike.jpg")).toBeVisible();

  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByText("No favorites yet.")).toBeVisible();
});

test("trash auto-advances to the next file", async ({ page, enter }) => {
  await openFolder(page, enter, "Paris");
  await tile(page, "eiffel.png").click();
  await page.keyboard.press("Delete");
  await expect(toast(page, "Moved 1 item to trash")).toBeVisible();
  await expect(tile(page, "eiffel.png")).toHaveCount(0);
  await expect(tile(page, "louvre.webp")).toHaveAttribute("aria-selected", "true");

  await page.keyboard.press("Delete");
  await expect(tile(page, "night.heic")).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ControlOrMeta+z");
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByRole("gridcell")).toHaveCount(4);
});

test("typing the correct passphrase unlocks automatically without pressing Enter", async ({ page, enter }) => {
  let locked = true;
  await page.route("**/api/session", async (route) => {
    if (!locked) {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ state: "locked", retry_after_ms: 0, mode: "dev", generation: 1 }),
    });
  });
  await page.route("**/api/unlock", async (route) => {
    const body = route.request().postDataJSON() as { passphrase?: string };
    if (body.passphrase === "correct-passphrase") {
      locked = false;
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fulfill({ status: 401 });
  });

  await enter();
  const input = page.getByLabel("Passphrase");
  await expect(input).toBeVisible();

  await input.fill("wrong-pass");
  await expect(input).toHaveValue("wrong-pass");
  await expect(page.getByRole("navigation", { name: "Library" })).toHaveCount(0);

  await input.fill("");
  await input.pressSequentially("correct-passphrase", { delay: 15 });
  await expect(page.getByRole("navigation", { name: "Library" })).toBeVisible({ timeout: 5_000 });
});

test("clicking empty space in the file grid clears the selection", async ({ page, enter }) => {
  await openFolder(page, enter, "Paris");
  const grid = page.getByRole("grid", { name: "Files" });
  const rename = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Rename/ });

  await tile(page, "louvre.webp").click();
  await expect(tile(page, "louvre.webp")).toHaveAttribute("aria-selected", "true");
  await expect(rename).toBeEnabled();
  const box = await grid.boundingBox();
  if (!box) throw new Error("grid has no box");
  await grid.click({ position: { x: box.width - 20, y: box.height - 20 } });
  await expect(tile(page, "louvre.webp")).toHaveAttribute("aria-selected", "false");
  await expect(tile(page, "louvre.webp")).not.toHaveClass(/focused/);
  await expect(rename).toBeDisabled();

  await tile(page, "eiffel.png").click();
  await page.keyboard.press("Delete");
  await expect(tile(page, "louvre.webp")).toHaveAttribute("aria-selected", "true");
  await grid.click({ position: { x: box.width - 20, y: box.height - 20 } });
  await expect(tile(page, "louvre.webp")).toHaveAttribute("aria-selected", "false");
  await page.keyboard.press("ControlOrMeta+z");
});

test("Favorite files and folders show a star in the grid and list", async ({ page, enter }) => {
  await openFolder(page, enter, "Paris");
  const star = tile(page, "night.heic").getByRole("img", { name: "Favorite" });
  await expect(star).toHaveCount(0);
  await tile(page, "night.heic").click();
  await page.keyboard.press("f");
  await expect(toast(page, "Added 1 item to favorites")).toBeVisible();
  await expect(star).toBeVisible();
  await expect(tile(page, "louvre.webp").getByRole("img", { name: "Favorite" })).toHaveCount(0);

  await page.keyboard.press("ControlOrMeta+z");
  await expect(star).toHaveCount(0);
});

test("pressing L locks Triptych", async ({ page, enter }) => {
  let locked = false;
  await page.route("**/api/lock", async (route) => {
    locked = true;
    await route.fulfill({ status: 204 });
  });
  await page.route("**/api/session", async (route) => {
    if (!locked) {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ state: "locked", retry_after_ms: 0, mode: "dev", generation: 1 }),
    });
  });
  await openFolder(page, enter);
  await page.keyboard.press("l");
  await expect(page.getByLabel("Passphrase")).toBeVisible();
  expect(locked).toBe(true);
});

test("sidebar view changes clear search; opening a folder keeps it", async ({ page, enter }) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "All files" }).click();
  const search = page.getByPlaceholder("Search", { exact: true });
  await search.fill("eiffel");
  await page.keyboard.press("Enter");
  await expect(tile(page, "eiffel.png").first()).toBeVisible();

  await tile(page, "Paris").first().dblclick();
  await expect(search).toHaveValue("eiffel");
  await expect(tile(page, "eiffel.png").first()).toBeVisible();

  await sidebar.getByRole("button", { name: "All files" }).click();
  await expect(search).toHaveValue("");
});

test("a folder can be tagged, and searching the tag finds the files inside it", async ({ page, enter }) => {
  await enter();
  await openSettings(page);
  await page.getByLabel("New tag name").fill("Europe");
  await page.getByRole("button", { name: "Add tag" }).click();
  await page.getByRole("region", { name: "Tags" }).getByRole("button", { name: /^Europe/ }).dblclick();
  await page.getByLabel("Pinned slot").selectOption("2");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved tag Europe");

  await openFolder(page, enter);
  await tile(page, "Paris").click();
  const chip = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Europe/ });
  await page.keyboard.press("2");
  await expect(toast(page, "Tagged Europe")).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "true");

  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "All files" }).click();
  await page.getByPlaceholder("Search", { exact: true }).fill("tag:Europe");
  await page.keyboard.press("Enter");
  await expect(tile(page, "eiffel.png")).toBeVisible();
  await expect(tile(page, "birthday.jpg")).toHaveCount(0);

  await page.getByPlaceholder("Search", { exact: true }).fill("");
  await page.keyboard.press("Enter");
  await openFolder(page, enter);
  await tile(page, "Paris").click();
  await page.keyboard.press("2");
  await expect(toast(page, "Untagged Europe")).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "false");
});
