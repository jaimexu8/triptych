import { expect, type Page, test } from "./fixtures";

const PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

interface FakeFile {
  name: string;
  width: number;
  height: number;
  fill?: string;
}

async function dropFiles(page: Page, selector: string, files: FakeFile[]) {
  await page.locator(selector).first().evaluate(async (target, specs) => {
    const transfer = new DataTransfer();
    for (const spec of specs) {
      const canvas = new OffscreenCanvas(spec.width, spec.height);
      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.fillStyle = spec.fill ?? `#${crypto.getRandomValues(new Uint8Array(3)).reduce((hex, b) => hex + b.toString(16).padStart(2, "0"), "")}`;
        ctx.fillRect(0, 0, spec.width, spec.height);
      }
      const blob = await canvas.convertToBlob({ type: "image/png" });
      transfer.items.add(new File([blob], spec.name, { type: "image/png" }));
    }
    for (const type of ["dragenter", "dragover", "drop"]) {
      target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: transfer }));
    }
  }, files);
}

async function openLocal(page: Page, enter: () => Promise<void>) {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
}

async function undoFromToast(page: Page, message: RegExp) {
  const toast = page.locator(".toast").filter({ hasText: message });
  await toast.getByRole("button", { name: "Undo" }).click();
}

async function slowUploads(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: 1_000_000,
  });
}

test("the Upload button puts files in the folder being viewed", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByLabel("Files to upload").setInputFiles({ name: "picked.png", mimeType: "image/png", buffer: PIXEL_PNG });

  await expect(page.getByRole("gridcell", { name: "picked.png", exact: true })).toBeVisible();
  await undoFromToast(page, /Uploaded 1 file/);
  await expect(page.getByRole("gridcell", { name: "picked.png", exact: true })).toHaveCount(0);
});

test("files dropped on the file view go to the current folder, and on a folder go into it", async ({ page, enter }) => {
  await openLocal(page, enter);
  await dropFiles(page, ".tile:has-text('Paris')", [{ name: "into-paris.png", width: 8, height: 8 }]);
  await expect(page.locator(".toast").filter({ hasText: "Uploaded 1 file" })).toBeVisible();
  await expect(page.getByRole("gridcell", { name: "into-paris.png", exact: true })).toHaveCount(0);

  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await expect(page.getByRole("gridcell", { name: "into-paris.png", exact: true })).toBeVisible();
  await undoFromToast(page, /Uploaded 1 file/);
  await expect(page.getByRole("gridcell", { name: "into-paris.png", exact: true })).toHaveCount(0);

  await dropFiles(page, "main.main", [
    { name: "here-1.png", width: 8, height: 8 },
    { name: "here-2.png", width: 8, height: 8 },
  ]);
  await expect(page.getByRole("gridcell", { name: "here-1.png", exact: true })).toBeVisible();
  await expect(page.getByRole("gridcell", { name: "here-2.png", exact: true })).toBeVisible();

  await undoFromToast(page, /Uploaded 2 files/);
  await expect(page.getByRole("gridcell", { name: "here-1.png", exact: true })).toHaveCount(0);
});

test("a file already in the library is held back until the user says to upload it anyway", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await dropFiles(page, "main.main", [{ name: "twin.png", width: 8, height: 8, fill: "#123456" }]);
  await expect(page.getByRole("gridcell", { name: "twin.png", exact: true })).toBeVisible();

  await dropFiles(page, "main.main", [
    { name: "twin.png", width: 8, height: 8, fill: "#123456" },
    { name: "fresh.png", width: 8, height: 8 },
  ]);
  const dialog = page.getByRole("alertdialog", { name: "This file is already in your library" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("Same as Paris/twin.png")).toBeVisible();
  await expect(page.getByRole("gridcell", { name: "fresh.png", exact: true })).toBeVisible();
  await expect(page.getByRole("gridcell", { name: "twin copy.png", exact: true })).toHaveCount(0);

  await dialog.getByRole("button", { name: "Skip it" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("gridcell", { name: "twin copy.png", exact: true })).toHaveCount(0);

  await dropFiles(page, "main.main", [{ name: "twin.png", width: 8, height: 8, fill: "#123456" }]);
  await dialog.getByRole("button", { name: "Upload anyway" }).click();
  await expect(page.getByRole("gridcell", { name: "twin copy.png", exact: true })).toBeVisible();

  const latestUpload = page.locator(".toast").filter({ hasText: /Uploaded 1 file/ }).last();
  for (const name of ["twin copy.png", "fresh.png", "twin.png"]) {
    await latestUpload.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByRole("gridcell", { name, exact: true })).toHaveCount(0);
  }
});

test("files that aren't media are refused by name", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByLabel("Files to upload").setInputFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("hi") });
  await expect(page.locator(".toast").filter({ hasText: "notes.txt wasn't uploaded" })).toBeVisible();
  await expect(page.getByRole("gridcell", { name: "notes.txt", exact: true })).toHaveCount(0);
});

test("images uploaded to Drive show beside each other in the viewer before they finish uploading", async ({ page, enter }) => {
  await page.setViewportSize({ width: 1920, height: 1000 });
  await enter();
  await page.request.put("/api/settings", { data: { focus_info_visible: false, focus_neighbors: true } });
  try {
    await page.reload();
    await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
    await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
    await expect(page.getByRole("gridcell", { name: /eiffel\.png/ })).toBeVisible();
    await dropFiles(page, "main.main", [
      { name: "zz-1.png", width: 300, height: 600 },
      { name: "zz-2.png", width: 300, height: 600 },
      { name: "zz-3.png", width: 300, height: 600 },
    ]);
    await page.getByRole("gridcell", { name: /zz-2\.png/ }).dblclick();

    await expect(page.getByRole("button", { name: "Previous: zz-1.png" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Next: zz-3.png" })).toBeVisible();
    await page.getByRole("toolbar", { name: "Viewer" }).getByRole("button", { name: /Back/ }).click();
    await undoFromToast(page, /Uploaded 3 files/);
    await expect(page.getByRole("gridcell", { name: /zz-2\.png/ })).toHaveCount(0);
  } finally {
    await page.request.put("/api/settings", { data: { focus_info_visible: true, focus_neighbors: false } });
  }
});

test("a slow upload shows its progress and can be cancelled", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await slowUploads(page);
  await page
    .getByLabel("Files to upload")
    .setInputFiles({ name: "slow.zip", mimeType: "application/zip", buffer: Buffer.alloc(20_000_000, 7) });

  const statusBar = page.locator(".statusbar");
  await expect(statusBar).toContainText(/Uploading slow\.zip: [\d.]+ (KB|MB) \/ [\d.]+ MB/);
  await statusBar.getByRole("button", { name: "Cancel upload" }).click();

  await expect(page.locator(".toast").filter({ hasText: "Upload cancelled" })).toBeVisible();
  await expect(statusBar).not.toContainText("slow.zip");
  await expect(page.getByRole("gridcell", { name: "slow.zip", exact: true })).toHaveCount(0);
});

test("many uploads share one line in the status bar and are listed on demand", async ({ page, enter }) => {
  await openLocal(page, enter);
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await slowUploads(page);
  const names = ["a", "b", "c", "d", "e"].map((n) => `${n}-${"long-name-".repeat(8)}.zip`);
  for (const [i, name] of names.entries()) {
    await page
      .getByLabel("Files to upload")
      .setInputFiles({ name, mimeType: "application/zip", buffer: Buffer.alloc(8_000_000, i + 1) });
  }

  const statusBar = page.locator(".statusbar");
  const summary = statusBar.getByRole("button", { name: /^5 uploads: / });
  await expect(summary).toBeVisible();
  expect(await statusBar.evaluate((bar) => bar.scrollWidth <= bar.clientWidth)).toBe(true);

  await summary.click();
  const panel = statusBar.getByRole("group", { name: "Uploads" });
  await expect(panel.getByRole("button", { name: "Cancel upload" })).toHaveCount(5);
  await expect(panel).toBeInViewport({ ratio: 1 });
  for (let left = 5; left > 0; left--) {
    await statusBar.getByRole("button", { name: "Cancel upload" }).first().click();
    await expect(statusBar.getByRole("button", { name: "Cancel upload" })).toHaveCount(left - 1);
  }
});
