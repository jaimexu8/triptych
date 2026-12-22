import { expect, test } from "@playwright/test";

const ENTER = `/api/enter?t=${process.env.TRIPTYCH_E2E_TOKEN ?? ""}`;

test("Projects workflow: create, drag-drop, fill slide, inspect, custom layout, reorder persistence, play, hotbar, delete", async ({
  page,
}) => {
  await page.goto(ENTER);

  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "New project" }).click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await expect(dialog).toBeVisible();
  await dialog.getByText("Slides", { exact: true }).click();
  await dialog.getByLabel("Project name").fill("My Vacation Slideshow");
  await dialog.getByLabel("Canvas size").selectOption("4:3");
  await dialog.getByRole("button", { name: "Create", exact: true }).click();

  await expect(page.getByText("My Vacation Slideshow", { exact: true })).toBeVisible();
  await expect(page.getByText("Slides · 1440 × 1080")).toBeVisible();

  const drawer = page.getByRole("complementary", { name: "Library media" });
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("Slides use images only.")).toBeVisible();

  const tiles = drawer.locator(".library-drawer-tile");
  await expect(tiles.first()).toBeVisible();
  const firstTileName = (await tiles.nth(0).locator(".library-drawer-name").textContent())?.trim() ?? "";
  const secondTileName = (await tiles.nth(1).locator(".library-drawer-name").textContent())?.trim() ?? "";
  const thirdTileName = (await tiles.nth(2).locator(".library-drawer-name").textContent())?.trim() ?? "";
  expect(firstTileName.length).toBeGreaterThan(0);

  const panel0 = page.locator('.editor-panel[data-panel-index="0"]');
  await tiles.nth(0).dragTo(panel0);
  await expect(panel0.locator(`img[alt="${firstTileName}"]`)).toBeVisible();

  await tiles.nth(1).click();
  await tiles.nth(2).click();
  await drawer.getByRole("button", { name: "Fill slide (2)" }).click();
  await expect(page.locator('.editor-panel[data-panel-index="0"]').locator(`img[alt="${secondTileName}"]`)).toBeVisible();
  await expect(page.locator('.editor-panel[data-panel-index="1"]').locator(`img[alt="${thirdTileName}"]`)).toBeVisible();

  await page.locator('.editor-panel[data-panel-index="0"] .editor-panel-btn').click();
  const inspector = page.getByRole("complementary", { name: "Panel inspector" });
  await expect(inspector).toBeVisible();
  await inspector.getByLabel("Fit").selectOption("contain");
  await expect(page.locator('.editor-panel[data-panel-index="0"] img')).toHaveCSS("object-fit", "contain");
  await inspector.getByRole("button", { name: "Close inspector" }).click();

  await page.getByRole("button", { name: "Custom", exact: true }).click();
  const customDialog = page.getByRole("dialog", { name: "Custom Layout" });
  await expect(customDialog).toBeVisible();
  await customDialog.getByRole("button", { name: "Split horizontally" }).click();
  await customDialog.getByLabel("Save for reuse across projects").fill("Four Split");
  await customDialog.getByRole("button", { name: "Save layout" }).click();
  await expect(customDialog.getByRole("button", { name: /Four Split/ })).toBeVisible();
  await customDialog.getByRole("button", { name: "Apply layout" }).click();
  await expect(page.locator(".editor-panel")).toHaveCount(4);

  await page.getByRole("button", { name: "2-up", exact: true }).click();
  await expect(page.locator(".editor-panel")).toHaveCount(2);
  await page.getByRole("button", { name: "3-up", exact: true }).click();
  await expect(page.locator(".editor-panel")).toHaveCount(3);

  await page.getByRole("button", { name: "Add slide" }).click();
  await expect(page.locator(".slide-thumb-btn")).toHaveCount(2);
  await tiles.nth(0).dragTo(page.locator('.editor-panel[data-panel-index="0"]'));
  await expect(page.locator('.editor-panel[data-panel-index="0"]').locator(`img[alt="${firstTileName}"]`)).toBeVisible();

  await page.getByRole("button", { name: "Move slide left" }).click();
  await expect(page.locator(".slide-thumb-btn").nth(0)).toHaveAttribute("aria-current", "true");
  await expect(page.locator('.editor-panel[data-panel-index="0"]').locator(`img[alt="${firstTileName}"]`)).toBeVisible();

  await page.locator(".editor-header").getByRole("button", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Open project My Vacation Slideshow" }).click();
  await expect(page.locator('.editor-panel[data-panel-index="0"]').locator(`img[alt="${firstTileName}"]`)).toBeVisible();

  await page.getByRole("button", { name: "Play", exact: true }).click();
  const player = page.locator(".project-player");
  await expect(player).toBeVisible();
  await expect(player.getByRole("button", { name: "Previous slide" })).toBeVisible();
  await expect(player.getByRole("button", { name: "Pause" })).toBeVisible();
  await expect(player.getByRole("button", { name: "Next slide" })).toBeVisible();

  const canvasBox = await player.locator(".player-canvas-wrap").boundingBox();
  expect(canvasBox).not.toBeNull();
  if (canvasBox) {
    expect(canvasBox.width / canvasBox.height).toBeCloseTo(4 / 3, 1);
  }

  await page.keyboard.press("Escape");
  await expect(player).not.toBeVisible();

  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  const parisCell = page.getByRole("gridcell", { name: "Paris", exact: true });
  await parisCell.dblclick();
  const eiffelTile = page.getByRole("gridcell", { name: "eiffel.png", exact: true });
  await eiffelTile.click();

  const projectBtn = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /\+ My Vacation Slideshow/ });
  await expect(projectBtn).toBeVisible();
  await projectBtn.click();
  await expect(page.locator(".toast").filter({ hasText: /Added 1 item to My Vacation Slideshow/ })).toBeVisible();

  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "Open project My Vacation Slideshow" }).click();
  await page.getByRole("button", { name: "Rename project My Vacation Slideshow" }).click();
  const renameDialog = page.getByRole("dialog", { name: "Rename Project" });
  await expect(renameDialog).toBeVisible();
  await renameDialog.getByLabel("Project name").fill("Holiday Deck");
  await renameDialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Rename project Holiday Deck" })).toBeVisible();

  await page.getByRole("button", { name: "Delete project Holiday Deck" }).click();
  const confirm = page.getByRole("alertdialog", { name: "Delete project?" });
  await expect(confirm).toBeVisible();
  await confirm.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();
  await expect(page.locator(".project-card", { hasText: "Holiday Deck" })).toHaveCount(0);
  await expect(page.locator(".project-card", { hasText: "My Vacation Slideshow" })).toHaveCount(0);
});

test("Vertical 9:16 project keeps 9:16 aspect ratio inside editor and player viewports", async ({ page }) => {
  await page.goto(ENTER);

  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Project name").fill("Vertical Story");
  await dialog.getByLabel("Canvas size").selectOption("9:16");
  await dialog.getByRole("button", { name: "Create", exact: true }).click();

  await expect(page.getByText("Vertical Story", { exact: true })).toBeVisible();
  await expect(page.getByText("Video · 1080 × 1920")).toBeVisible();

  const viewport = page.viewportSize();
  expect(viewport).not.toBeNull();
  const areaBox = await page.locator(".editor-canvas-area").boundingBox();
  const editorBox = await page.locator(".editor-canvas").boundingBox();
  expect(areaBox).not.toBeNull();
  expect(editorBox).not.toBeNull();
  if (viewport && areaBox && editorBox) {
    expect(editorBox.width).toBeGreaterThan(0);
    expect(editorBox.height).toBeGreaterThan(0);
    expect(editorBox.width / editorBox.height).toBeCloseTo(9 / 16, 2);
    expect(editorBox.x).toBeGreaterThanOrEqual(areaBox.x - 1);
    expect(editorBox.y).toBeGreaterThanOrEqual(areaBox.y - 1);
    expect(editorBox.x + editorBox.width).toBeLessThanOrEqual(areaBox.x + areaBox.width + 1);
    expect(editorBox.y + editorBox.height).toBeLessThanOrEqual(areaBox.y + areaBox.height + 1);
    expect(editorBox.x + editorBox.width).toBeLessThanOrEqual(viewport.width + 1);
    expect(editorBox.y + editorBox.height).toBeLessThanOrEqual(viewport.height + 1);
  }

  await page.getByRole("button", { name: "Play", exact: true }).click();
  const player = page.locator(".project-player");
  await expect(player).toBeVisible();
  const playerBox = await player.locator(".player-canvas-wrap").boundingBox();
  expect(playerBox).not.toBeNull();
  if (viewport && playerBox) {
    expect(playerBox.width).toBeGreaterThan(0);
    expect(playerBox.height).toBeGreaterThan(0);
    expect(playerBox.width / playerBox.height).toBeCloseTo(9 / 16, 2);
    expect(playerBox.x).toBeGreaterThanOrEqual(-1);
    expect(playerBox.y).toBeGreaterThanOrEqual(-1);
    expect(playerBox.x + playerBox.width).toBeLessThanOrEqual(viewport.width + 1);
    expect(playerBox.y + playerBox.height).toBeLessThanOrEqual(viewport.height + 1);
  }

  await page.keyboard.press("Escape");
  await expect(player).not.toBeVisible();
});

test("Auto-placement dialog configures panel rules, runs placement, swaps, and reshuffles", async ({ page }) => {
  await page.goto(ENTER);

  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByRole("dialog", { name: "New project" }).getByText("Slides", { exact: true }).click();
  await page.getByLabel("Project name").fill("Auto Place Demo");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  await expect(page.getByText("Auto Place Demo", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Auto-place", exact: true }).click();

  const autoDialog = page.getByRole("dialog", { name: "Auto-placement" });
  await expect(autoDialog).toBeVisible();
  await expect(autoDialog.getByText("Maximum full slides possible:")).toBeVisible();

  await autoDialog.getByRole("button", { name: "Run Auto-Placement" }).click();
  await expect(autoDialog).not.toBeVisible();

  await expect(page.locator(".editor-panel .editor-panel-media").first()).toBeVisible();

  const swapBtn = page.locator(".btn-swap").first();
  await expect(swapBtn).toBeVisible();
  await swapBtn.click();
  await expect(page.locator(".toast").filter({ hasText: /Swapped panel media/ })).toBeVisible();

  await page.getByRole("button", { name: "Reshuffle", exact: true }).click();
  await expect(page.locator(".toast").filter({ hasText: /Reshuffled unlocked panels/ })).toBeVisible();
});

test("Export dialog opens on seeded slide, runs background export, and displays download link", async ({ page }) => {
  await page.goto(ENTER);

  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByRole("dialog", { name: "New project" }).getByText("Slides", { exact: true }).click();
  await page.getByLabel("Project name").fill("Export Test Deck");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  await expect(page.getByText("Export Test Deck", { exact: true })).toBeVisible();

  const drawer = page.getByRole("complementary", { name: "Library media" });
  const tiles = drawer.locator(".library-drawer-tile");
  await expect(tiles.first()).toBeVisible();
  await tiles.nth(0).click();
  await tiles.nth(1).click();
  await drawer.getByRole("button", { name: "Fill slide (2)" }).click();
  await expect(page.locator(".editor-panel img")).toHaveCount(2);

  await page.getByRole("button", { name: "Export", exact: true }).click();

  const exportDialog = page.getByRole("dialog", { name: "Export Project" });
  await expect(exportDialog).toBeVisible();
  await expect(exportDialog.getByRole("heading", { name: "Export Project", exact: true })).toBeVisible();

  const startBtn = exportDialog.locator(".btn-start-export");
  await expect(startBtn).toBeVisible();
  await startBtn.click();

  const downloadLink = exportDialog.getByRole("link", { name: "Download export", exact: true });
  await expect(downloadLink).toBeVisible({ timeout: 15000 });
  await expect(downloadLink).toHaveAttribute("href", /\/api\/projects\/exports\/\d+\/download/);
  await expect(exportDialog.getByText(/Saved to Google Drive: Triptych Exports\//)).toBeVisible();

  await exportDialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(exportDialog).not.toBeVisible();

  await sidebar.getByRole("button", { name: "Projects" }).click();
  const exports = page.getByRole("region", { name: "Exports" });
  const row = exports.getByRole("listitem").filter({ hasText: "Export Test Deck" }).first();
  await expect(row).toContainText("Saved to Google Drive");
  await expect(row.getByRole("link", { name: "Download" })).toHaveAttribute("href", /\/api\/projects\/exports\/\d+\/download/);
  await row.getByRole("button", { name: "Show in library" }).click();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Triptych Exports", exact: true })).toBeVisible();
  await expect(page.getByRole("gridcell", { name: /^Export_Test_Deck_\d+\.png$/ })).toBeVisible();
});

test("double-clicking media in the project editor opens a preview", async ({ page }) => {
  await page.goto(ENTER);
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  const create = page.getByRole("dialog", { name: "New project" });
  await create.getByText("Slides", { exact: true }).click();
  await create.getByLabel("Project name").fill("Preview Check");
  await create.getByRole("button", { name: "Create", exact: true }).click();

  const drawer = page.getByRole("complementary", { name: "Library media" });
  const tile = drawer.locator(".library-drawer-tile").first();
  const name = (await tile.locator(".library-drawer-name").textContent())?.trim() ?? "";

  await tile.dblclick();
  const preview = page.getByRole("dialog", { name });
  await expect(preview.locator(`img[alt="${name}"]`)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(preview).toHaveCount(0);

  const panel = page.locator('.editor-panel[data-panel-index="0"]');
  await tile.dragTo(panel);
  await expect(panel.locator(`img[alt="${name}"]`)).toBeVisible();
  await panel.locator(".editor-panel-btn").dblclick();
  await expect(preview.locator(`img[alt="${name}"]`)).toBeVisible();
  await preview.getByRole("button", { name: /close/i }).click();
  await expect(preview).toHaveCount(0);
});

test("video project: build a timeline, set durations in m:ss, undo and redo, play", async ({ page }) => {
  await page.goto(ENTER);
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  const create = page.getByRole("dialog", { name: "New project" });
  await expect(create.getByRole("radio", { name: /^Video/ })).toBeChecked();
  await create.getByLabel("Project name").fill("Holiday Cut");
  await create.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByText("Video · 1920 × 1080")).toBeVisible();

  const undo = page.getByRole("button", { name: "Undo", exact: true });
  const redo = page.getByRole("button", { name: "Redo", exact: true });
  await expect(undo).toBeDisabled();

  const drawer = page.getByRole("complementary", { name: "Library media" });
  const tiles = drawer.locator(".library-drawer-tile");
  await expect(tiles.first()).toBeVisible();
  await tiles.nth(0).click();
  await tiles.nth(1).click();
  await drawer.getByRole("button", { name: "Add to timeline (2)" }).click();

  const timeline = page.getByRole("region", { name: "Timeline" });
  const clips = timeline.locator(".timeline-clip");
  await expect(clips).toHaveCount(2);
  await expect(timeline.locator(".timeline-time")).toHaveText(/\/ 0:10$/);

  const inspector = page.getByRole("complementary", { name: "Clip inspector" });
  const showFor = inspector.getByLabel("Show for");
  await showFor.fill("0:12.5");
  await showFor.press("Enter");
  await expect(timeline.locator(".timeline-time")).toHaveText(/\/ 0:17\.5$/);

  await undo.click();
  await expect(timeline.locator(".timeline-time")).toHaveText(/\/ 0:10$/);
  await redo.click();
  await expect(timeline.locator(".timeline-time")).toHaveText(/\/ 0:17\.5$/);

  await clips.first().click();
  await page.keyboard.press("Delete");
  await expect(clips).toHaveCount(1);
  await page.keyboard.press("ControlOrMeta+z");
  await expect(clips).toHaveCount(2);

  await clips.first().click();
  const canvasMedia = page.locator(".editor-canvas .editor-panel-media");
  await inspector.getByRole("button", { name: "Rotate right" }).click();
  await expect(canvasMedia).toHaveAttribute("style", /rotate\(90deg\)/);
  await inspector.getByRole("button", { name: "Flip horizontal" }).click();
  await expect(canvasMedia).toHaveAttribute("style", /rotate\(270deg\) scaleX\(-1\)/);
  await inspector.getByRole("button", { name: "Reset" }).click();
  await expect(canvasMedia).not.toHaveAttribute("style", /rotate|scaleX/);

  const timelinePane = page.locator(".editor-hotbar");
  const startHeight = (await timelinePane.boundingBox())?.height ?? 0;
  const splitter = page.getByRole("separator", { name: "Resize timeline" });
  await splitter.focus();
  await page.keyboard.press("Home");
  await expect.poll(async () => (await timelinePane.boundingBox())?.height ?? 0).toBeLessThan(startHeight);
  await splitter.dblclick();
  await expect.poll(async () => (await timelinePane.boundingBox())?.height ?? 0).toBe(startHeight);

  await page.getByRole("button", { name: "Play", exact: true }).click();
  const player = page.getByRole("dialog", { name: "Playing Holiday Cut" });
  await expect(player.getByRole("img")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(player).toHaveCount(0);
});
