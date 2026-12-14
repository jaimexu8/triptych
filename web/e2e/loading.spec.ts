import { expect, test } from "./fixtures";

test("a spinner shows while a folder loads and a skeleton while a preview loads", async ({ page, enter }) => {
  await enter();
  await expect(page.getByRole("gridcell").first()).toBeVisible();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await sidebar.getByRole("button", { name: "All files" }).click();
  await expect(page.getByRole("gridcell").first()).toBeVisible();

  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let releasePreview: () => void = () => undefined;
  const previewGate = new Promise<void>((resolve) => {
    releasePreview = resolve;
  });
  await page.route(/\/api\/folders\/\d+\/preview/, async (route) => {
    await previewGate;
    await route.continue();
  });
  await page.route(/\/api\/browse\?/, async (route) => {
    await gate;
    await route.continue();
  });
  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  const spinner = page.getByRole("status", { name: "Loading files…" });
  await expect(spinner).toBeVisible();
  release();
  await expect(page.getByRole("gridcell", { name: "Paris", exact: true })).toBeVisible();
  await expect(spinner).toHaveCount(0);

  await page.getByRole("gridcell", { name: "Family", exact: true }).dblclick();
  await expect(page.getByRole("gridcell", { name: "Alice", exact: true })).toBeVisible();
  await page.getByRole("gridcell", { name: "Alice", exact: true }).hover();
  const popover = page.getByRole("tooltip");
  await expect(popover.locator(".skeleton").first()).toBeVisible();
  releasePreview();
  await expect(popover).toContainText(/\d+ images?/);
  await expect(popover.locator(".skeleton")).toHaveCount(0);
});

test("the viewer shows a spinner until the file loads", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(/\/api\/media\/\d+\/file/, async (route) => {
    await gate;
    await route.continue();
  });
  await page.getByRole("gridcell", { name: "eiffel.png", exact: true }).dblclick();
  const spinner = page.locator(".focus-stage").getByRole("status", { name: "Loading…" });
  await expect(spinner).toBeVisible();
  release();
  await expect(spinner).toHaveCount(0);
  await expect(page.locator(".focus-stage img")).toBeVisible();
});
