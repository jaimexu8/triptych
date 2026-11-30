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
