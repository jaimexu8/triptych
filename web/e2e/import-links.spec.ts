import { expect, test } from "./fixtures";

const FOLDER = "Harbour day night [Demo1]";

test("a post link saves its files to a folder of its own, and undo removes them", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("button", { name: "Import link" }).click();
  const dialog = page.getByRole("dialog", { name: "Import from link" });
  const links = dialog.getByLabel("Links, one per line");

  await links.fill("https://elsewhere.example/post/Demo1");
  await dialog.getByRole("button", { name: "Import", exact: true }).click();
  await expect(dialog.getByRole("alert")).toHaveText("Link 1 is not a link to a post");

  await links.fill("http://127.0.0.1/post/Demo1");
  await dialog.getByRole("button", { name: "Import", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator(".toast").filter({ hasText: `Imported 3 files into ${FOLDER}` })).toBeVisible();

  await page.getByRole("gridcell", { name: "Imports", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: FOLDER, exact: true }).dblclick();
  for (const name of ["001_dawn.png", "002_clip_hd.png", "003_dusk.png"]) {
    await expect(page.getByRole("gridcell", { name, exact: true })).toBeVisible();
  }

  const topbar = page.locator("header.topbar");
  await topbar.getByRole("button", { name: "Imports", exact: true }).click();
  await expect(page.getByRole("gridcell", { name: FOLDER, exact: true })).toBeVisible();
  await topbar.getByRole("button", { name: /^Undo/ }).click();
  await expect(page.getByRole("gridcell", { name: FOLDER, exact: true })).toHaveCount(0);
});

test("a profile link saves everything the profile lists", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("button", { name: "Import link" }).click();
  const dialog = page.getByRole("dialog", { name: "Import from link" });
  await dialog.getByLabel("Links, one per line").fill("http://127.0.0.1/walks");
  await dialog.getByRole("button", { name: "Import", exact: true }).click();
  const folder = "Walks 2026 [Harbour-Walks]";
  await expect(page.locator(".toast").filter({ hasText: `Imported 3 files into ${folder}` })).toBeVisible();

  await page.getByRole("gridcell", { name: "Imports", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: folder, exact: true }).dblclick();
  for (const name of ["1_old.png", "2_reel.png", "3_new one.png"]) {
    await expect(page.getByRole("gridcell", { name, exact: true })).toBeVisible();
  }
});
