import { expect, test } from "./fixtures";

test("archiving a local file uploads it to the Drive Archive, which loads previews only on interaction", async ({
  page,
  enter,
}) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Archive", exact: true })).toBeVisible();
  const navButtons = await sidebar.getByRole("button").allInnerTexts();
  expect(navButtons.indexOf("Projects")).toBeLessThan(navButtons.indexOf("Archive"));
  expect(navButtons.indexOf("Archive")).toBeLessThan(navButtons.indexOf("Duplicates"));

  await sidebar.getByRole("button", { name: "library" }).click();
  const panorama = page.getByRole("gridcell", { name: "wide_panorama.jpg", exact: true });
  await panorama.click();
  await page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Archive/ }).click();
  await expect(panorama).toHaveCount(0, { timeout: 15_000 });

  const thumbRequests: number[][] = [];
  page.on("request", (req) => {
    if (req.url().endsWith("/api/thumbs/request")) {
      thumbRequests.push((req.postDataJSON() as { ids: number[] }).ids);
    }
  });

  const archiveButton = sidebar.getByRole("button", { name: "Archive", exact: true });
  await expect(archiveButton).toBeEnabled();
  await archiveButton.click();
  await expect(archiveButton).toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByRole("button", { name: "Google Drive" })).not.toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Archive/ })).toHaveCount(0);

  const archived = page.getByRole("gridcell", { name: "wide_panorama.jpg", exact: true });
  await expect(archived).toBeVisible();
  await expect(archived.locator(".placeholder")).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(thumbRequests).toEqual([]);

  await archived.click();
  await expect.poll(() => thumbRequests).toHaveLength(1);
  expect(thumbRequests[0]).toHaveLength(1);
  const thumb = archived.locator("img");
  await expect(thumb).toBeVisible({ timeout: 15_000 });
  await expect.poll(() => thumb.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
});

test("the Archive opens with a message when nothing is archived yet", async ({ page, enter }) => {
  await page.route(/\/api\/browse\?.*view=archive/, async (route) => {
    await route.fulfill({ json: { total: 0, folders: 0, media: 0, offset: 0, items: [], breadcrumb: [] } });
  });
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  const archive = sidebar.getByRole("button", { name: "Archive", exact: true });
  await expect(archive).toBeEnabled();
  await archive.click();
  await expect(archive).toHaveAttribute("aria-current", "page");
  await expect(page.getByText(/Nothing archived yet/)).toBeVisible();
  await expect(page.getByLabel("Path").getByRole("button", { name: "Archive" })).toBeVisible();
});
