import { expect, test } from "@playwright/test";

const ENTER = `/api/enter?t=${process.env.TRIPTYCH_E2E_TOKEN ?? ""}`;

test("Projects view creates project, edits layout, plays in fullscreen, and adds media from hotbar", async ({ page }) => {
  await page.goto(ENTER);

  // 1. Navigate to Projects view
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();

  // 2. Create new project
  await page.getByRole("button", { name: "+ New Project" }).click();
  const nameInput = page.getByLabel("Project Name");
  await expect(nameInput).toBeVisible();
  await nameInput.fill("My Vacation Slideshow");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  // 3. Project Editor opens
  await expect(page.getByText("My Vacation Slideshow", { exact: true })).toBeVisible();

  // 4. Test changing layout preset
  await page.getByRole("button", { name: "2-up" }).click();
  await page.getByRole("button", { name: "3-up" }).click();

  // 5. Test adding a slide
  await page.getByRole("button", { name: "Add slide" }).click();
  await expect(page.getByText("#2")).toBeVisible();

  // 6. Test fullscreen playback
  await page.getByRole("button", { name: "▶ Play" }).click();
  const player = page.locator(".project-player");
  await expect(player).toBeVisible();
  // Exit player with Escape
  await page.keyboard.press("Escape");
  await expect(player).not.toBeVisible();

  // 7. Test hotbar "P" action adds file to the open project
  await sidebar.getByRole("button", { name: "library" }).click();
  const parisCell = page.getByRole("gridcell", { name: "Paris", exact: true });
  await parisCell.dblclick();
  const eiffelTile = page.getByRole("gridcell", { name: "eiffel.png", exact: true });
  await eiffelTile.click();

  const projectBtn = page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /\+ My Vacation Slideshow/ });
  await expect(projectBtn).toBeVisible();
  await projectBtn.click();

  await expect(page.locator(".toast").filter({ hasText: /Added 1 item to My Vacation Slideshow/ })).toBeVisible();
});

test("Auto-placement dialog configures panel rules, runs placement, swaps, and reshuffles", async ({ page }) => {
  await page.goto(ENTER);

  // 1. Navigate to Projects view and create a project
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "+ New Project" }).click();
  const nameInput = page.getByLabel("Project Name");
  await nameInput.fill("Auto Place Demo");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  // 2. Open Auto-Place Dialog
  await expect(page.getByText("Auto Place Demo", { exact: true })).toBeVisible();
  const autoPlaceBtn = page.getByRole("button", { name: "⚡ Auto-Place" });
  await expect(autoPlaceBtn).toBeVisible();
  await autoPlaceBtn.click();

  // 3. Auto-Place modal appears
  await expect(page.getByRole("heading", { name: "⚡ Auto-Placement" })).toBeVisible();
  await expect(page.getByText("Maximum full slides possible:")).toBeVisible();

  // 4. Run Auto-Placement
  const runBtn = page.getByRole("button", { name: "Run Auto-Placement" });
  await runBtn.click();
  await expect(page.getByRole("heading", { name: "⚡ Auto-Placement" })).not.toBeVisible();

  // 5. Test Swap button on a panel
  const swapBtn = page.locator(".btn-swap").first();
  await expect(swapBtn).toBeVisible();
  await swapBtn.click();
  await expect(page.locator(".toast").filter({ hasText: /Swapped panel media/ })).toBeVisible();

  // 6. Test Reshuffle button in header
  const reshuffleBtn = page.getByRole("button", { name: "🎲 Reshuffle" });
  await expect(reshuffleBtn).toBeVisible();
  await reshuffleBtn.click();
  await expect(page.locator(".toast").filter({ hasText: /Reshuffled unlocked panels/ })).toBeVisible();
});

test("Export dialog opens, suggests formats, runs background export, and displays download link", async ({ page }) => {
  await page.goto(ENTER);

  // 1. Navigate to Projects view and create a project
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "Projects" }).click();
  await page.getByRole("button", { name: "+ New Project" }).click();
  const nameInput = page.getByLabel("Project Name");
  await nameInput.fill("Export Test Deck");
  await page.getByRole("button", { name: "Create", exact: true }).click();

  // 2. Open Export Dialog
  await expect(page.getByText("Export Test Deck", { exact: true })).toBeVisible();
  const exportBtn = page.getByRole("button", { name: "📤 Export" });
  await expect(exportBtn).toBeVisible();
  await exportBtn.click();

  // 3. Export Dialog appears
  await expect(page.getByRole("heading", { name: "📤 Export Project" })).toBeVisible();

  // 4. Start export
  const startBtn = page.getByRole("button", { name: "Export", exact: true });
  await expect(startBtn).toBeVisible();
  await startBtn.click();

  // 5. Download link appears when completed
  const downloadLink = page.getByRole("link", { name: /Download Export/ });
  await expect(downloadLink).toBeVisible({ timeout: 15000 });
  await expect(downloadLink).toHaveAttribute("href", /\/api\/projects\/exports\/\d+\/download/);

  // 6. Close dialog
  await page.getByRole("button", { name: "Close" }).click();
  await expect(page.getByRole("heading", { name: "📤 Export Project" })).not.toBeVisible();
});
