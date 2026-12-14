import { expect, test } from "./fixtures";

test("archiving a Drive folder moves it to the Drive Archive, which loads previews only on interaction", async ({
  page,
  enter,
}) => {
  await enter();
  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Archive", exact: true })).toBeVisible();
  const navButtons = await sidebar.getByRole("button").allInnerTexts();
  expect(navButtons.indexOf("Projects")).toBeLessThan(navButtons.indexOf("Archive"));
  expect(navButtons.indexOf("Archive")).toBeLessThan(navButtons.indexOf("Duplicates"));

  await sidebar.getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Trips", exact: true }).dblclick();
  const folder2023 = page.getByRole("gridcell", { name: "2023", exact: true });
  await folder2023.click();
  await page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Archive/ }).click();
  await expect(folder2023).toHaveCount(0, { timeout: 15_000 });

  try {
    const archiveButton = sidebar.getByRole("button", { name: "Archive", exact: true });
    await expect(archiveButton).toBeEnabled();
    await archiveButton.click();
    await expect(archiveButton).toHaveAttribute("aria-current", "page");
    await expect(sidebar.getByRole("button", { name: "Google Drive" })).not.toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("toolbar", { name: "Actions" }).getByRole("button", { name: /Archive/ })).toHaveCount(0);

    await page.waitForTimeout(300);
    const thumbRequests: number[][] = [];
    page.on("request", (req) => {
      if (req.url().endsWith("/api/thumbs/request")) {
        thumbRequests.push((req.postDataJSON() as { ids: number[] }).ids);
      }
    });

    await page.getByRole("gridcell", { name: "2023", exact: true }).dblclick();
    const archived = page.getByRole("gridcell", { name: "beach_3.jpg", exact: true });
    await expect(archived).toBeVisible();
    await expect(archived.locator(".placeholder")).toBeVisible();
    await page.waitForTimeout(300);
    expect(thumbRequests).toEqual([]);

    await archived.click();
    await expect.poll(() => thumbRequests).toHaveLength(1);
    expect(thumbRequests[0]).toHaveLength(1);
    const thumb = archived.locator("img");
    await expect(thumb).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => thumb.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
  } finally {
    await page.request.post("/api/actions/undo");
  }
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
