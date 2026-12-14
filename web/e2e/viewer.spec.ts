import { expect, type Page, test } from "./fixtures";

const DEFAULTS = {
  thumb_size: 180,
  hotbar_visible: true,
  filmstrip_visible: true,
  filmstrip_collapsed: false,
  focus_neighbors: false,
  focus_info_visible: true,
  auto_advance: true,
  view_mode: "grid",
  sort_field: "name",
  sort_desc: false,
};

async function settings(page: Page, changes: Record<string, unknown>) {
  const response = await page.request.put("/api/settings", { data: changes });
  expect(response.ok()).toBe(true);
}

test.afterEach(async ({ page }) => {
  await settings(page, DEFAULTS);
});

async function openParis(page: Page, enter: () => Promise<void>) {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
}

test("Ctrl +/- resizes grid thumbnails and there is no size slider", async ({ page, enter }) => {
  await openParis(page, enter);
  await expect(page.getByLabel("Thumbnail size")).toHaveCount(0);
  const tile = page.getByRole("gridcell", { name: "eiffel.png", exact: true });
  const before = (await tile.boundingBox())?.width ?? 0;
  await page.keyboard.press("ControlOrMeta+=");
  await expect.poll(async () => (await tile.boundingBox())?.width ?? 0).toBeGreaterThan(before);
  await page.keyboard.press("ControlOrMeta+-");
  await page.keyboard.press("ControlOrMeta+-");
  await expect.poll(async () => (await tile.boundingBox())?.width ?? 0).toBeLessThan(before);
  await page.keyboard.press("ControlOrMeta+0");
  await expect.poll(async () => Math.round((await tile.boundingBox())?.width ?? 0)).toBe(Math.round(before));
});

test("the hotbar hides from its own bar and comes back from the tab in its place", async ({ page, enter }) => {
  await openParis(page, enter);
  await expect(page.getByRole("button", { name: "Toggle hotbar (H)" })).toHaveCount(0);
  const hotbar = page.getByRole("toolbar", { name: "Actions" });
  await hotbar.getByRole("button", { name: "Hide hotbar" }).click();
  await expect(hotbar).toHaveCount(0);
  await page.getByRole("button", { name: "Show hotbar" }).click();
  await expect(hotbar).toBeVisible();
});

test("the viewer shows a collapsible thumbnail strip of the folder", async ({ page, enter }) => {
  await openParis(page, enter);
  await page.getByRole("gridcell", { name: "eiffel.png", exact: true }).dblclick();
  const strip = page.getByRole("group", { name: "Thumbnails" });
  await expect(strip.getByRole("button")).toHaveCount(4);
  await expect(strip.getByRole("button", { name: "eiffel.png" })).toHaveAttribute("aria-current", "true");

  await strip.getByRole("button", { name: "louvre.webp" }).click();
  await expect(page.getByRole("complementary", { name: "File info" }).getByRole("heading", { level: 2 })).toHaveText("louvre.webp");
  await expect(strip.getByRole("button", { name: "louvre.webp" })).toHaveAttribute("aria-current", "true");

  await page.getByRole("button", { name: "Collapse thumbnails" }).click();
  await expect(strip).toHaveCount(0);
  await page.getByRole("button", { name: "Expand thumbnails" }).click();
  await expect(strip).toBeVisible();

  await page.keyboard.press("s");
  await expect(page.getByRole("button", { name: "Expand thumbnails" })).toHaveCount(0);
  await expect(strip).toHaveCount(0);
  await page.getByRole("toolbar", { name: "Viewer" }).getByRole("button", { name: "Thumbnails" }).click();
  await expect(strip).toBeVisible();
});

test("the viewer shows previous and next media beside portrait media at full size", async ({ page, enter }) => {
  await page.setViewportSize({ width: 1920, height: 1000 });
  await enter();
  await settings(page, { sort_field: "aspect", sort_desc: false, focus_info_visible: false });
  await page.reload();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "All files" }).click();
  await page.getByRole("gridcell").nth(1).dblclick();

  const current = page.locator(".focus-stage img").first();
  await expect(current).toBeVisible();
  const alone = await current.boundingBox();
  await expect(page.getByRole("button", { name: /^Previous:/ })).toHaveCount(0);

  await page.keyboard.press("n");
  const prev = page.getByRole("button", { name: /^Previous:/ });
  const next = page.getByRole("button", { name: /^Next:/ });
  await expect(prev).toBeVisible();
  await expect(next).toBeVisible();

  const shown = await page.locator(".focus-current").boundingBox();
  const prevBox = await prev.boundingBox();
  const nextBox = await next.boundingBox();
  if (!alone || !shown || !prevBox || !nextBox) throw new Error("missing layout");
  expect(Math.abs(shown.height - alone.height)).toBeLessThanOrEqual(2);
  expect(Math.abs(prevBox.height - shown.height)).toBeLessThanOrEqual(1);
  expect(Math.abs(nextBox.height - shown.height)).toBeLessThanOrEqual(1);
  expect(prevBox.x + prevBox.width).toBeLessThanOrEqual(shown.x);
  expect(nextBox.x).toBeGreaterThanOrEqual(shown.x + shown.width);

  const nextName = (await next.getAttribute("title")) ?? "";
  await next.click();
  await expect(page.getByRole("button", { name: `Previous: ${nextName}` })).toHaveCount(0);
  await expect(page.locator(".focus-current img, .focus-stage > img").first()).toHaveAttribute("alt", nextName);
});

test("viewer controls, undo, and auto-advance live outside the hotbar", async ({ page, enter }) => {
  await openParis(page, enter);
  const hotbar = page.getByRole("toolbar", { name: "Actions" });
  for (const name of [/Undo/, /Redo/, /Auto-advance/, /^Open/, /^Select all/]) {
    await expect(hotbar.getByRole("button", { name })).toHaveCount(0);
  }
  await expect(page.getByRole("banner").getByRole("button", { name: "Undo" })).toBeVisible();
  const auto = page.getByRole("contentinfo").getByRole("button", { name: /Auto-advance/ });
  await expect(auto).toHaveText("Auto-advance on");
  await auto.click();
  await expect(auto).toHaveText("Auto-advance off");
  await auto.click();

  const layout = page.getByRole("group", { name: "Layout" });
  await layout.getByRole("button", { name: "List" }).click();
  await expect(layout.getByRole("button", { name: "List" })).toHaveAttribute("aria-pressed", "true");
  await expect(layout.getByRole("button", { name: "Grid" })).toHaveAttribute("aria-pressed", "false");
  await layout.getByRole("button", { name: "Grid" }).click();

  await page.getByRole("gridcell", { name: "eiffel.png", exact: true }).dblclick();
  const viewer = page.getByRole("toolbar", { name: "Viewer" });
  await expect(viewer.getByText("2 / 4")).toBeVisible();
  await expect(hotbar.getByRole("button", { name: /Back/ })).toHaveCount(0);
  await viewer.getByRole("button", { name: /Back/ }).click();
  await expect(viewer).toHaveCount(0);
});

test("stepping to the next file in the viewer shows it from memory without fetching it again", async ({ page, enter }) => {
  await openParis(page, enter);
  await page.getByRole("gridcell", { name: "eiffel.png", exact: true }).dblclick();
  const strip = page.getByRole("group", { name: "Thumbnails" });
  await expect(strip.getByRole("button", { name: "eiffel.png" })).toHaveAttribute("aria-current", "true");
  const preloaded = page.waitForResponse((r) => /\/api\/media\/\d+\/file$/.test(r.url()) && r.ok());
  await preloaded;
  await page.waitForLoadState("networkidle");

  const thumb = (await strip.getByRole("button", { name: "louvre.webp" }).locator("img").getAttribute("src")) ?? "";
  const louvreFile = thumb.replace(/\/thumb$/, "/file");
  expect(louvreFile).toMatch(/^\/api\/media\/\d+\/file$/);
  const fetched: string[] = [];
  page.on("request", (r) => {
    fetched.push(new URL(r.url()).pathname);
  });
  await strip.getByRole("button", { name: "louvre.webp" }).click();

  const stage = page.locator(".focus-stage img").first();
  await expect(stage).toHaveAttribute("src", /^blob:/);
  await expect.poll(() => stage.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
  expect(fetched).not.toContain(louvreFile);
});
