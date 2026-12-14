import { readFile } from "node:fs/promises";

import { expect, type Page, test } from "./fixtures";

async function openLocal(page: Page, enter: () => Promise<void>) {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
}

test("Download saves one selected file as itself", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: "eiffel.png", exact: true }).click();

  const download = page.waitForEvent("download");
  await page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /^Download/ }).click();

  expect((await download).suggestedFilename()).toBe("eiffel.png");
  await expect(page.locator(".toast").filter({ hasText: "Downloading eiffel.png" })).toBeVisible();
});

test("D downloads a selection of files and folders as one zip", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).click();
  await page.getByRole("gridcell", { name: "Family", exact: true }).click({ modifiers: ["ControlOrMeta"] });

  const download = page.waitForEvent("download");
  await page.keyboard.press("d");

  const saved = await download;
  expect(saved.suggestedFilename()).toBe("Triptych download.zip");
  const path = await saved.path();
  const bytes = await readFile(path);
  expect(bytes.subarray(0, 2).toString()).toBe("PK");
  await expect(page.locator(".toast").filter({ hasText: /Downloading \d+ files as Triptych download\.zip/ })).toBeVisible();
});
