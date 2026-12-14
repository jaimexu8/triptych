import { expect, type Page, test } from "./fixtures";

function makePdf(pages: number, width = 612, height = 792): Buffer {
  const objects: string[] = [];
  const kids = Array.from({ length: pages }, (_, i) => `${String(4 + i * 2)} 0 R`).join(" ");
  objects.push("<< /Type /Catalog /Pages 2 0 R >>");
  objects.push(`<< /Type /Pages /Kids [${kids}] /Count ${String(pages)} >>`);
  objects.push("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
  for (let i = 0; i < pages; i++) {
    const content = `BT /F1 96 Tf 72 600 Td (Page ${String(i + 1)}) Tj ET`;
    objects.push(
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${String(width)} ${String(height)}] /Resources << /Font << /F1 3 0 R >> >> /Contents ${String(5 + i * 2)} 0 R >>`,
    );
    objects.push(`<< /Length ${String(content.length)} >>\nstream\n${content}\nendstream`);
  }
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((body, i) => {
    offsets.push(out.length);
    out += `${String(i + 1)} 0 obj\n${body}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${String(objects.length + 1)}\n0000000000 65535 f \n`;
  for (const offset of offsets) out += `${String(offset).padStart(10, "0")} 00000 n \n`;
  out += `trailer\n<< /Size ${String(objects.length + 1)} /Root 1 0 R >>\nstartxref\n${String(xref)}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

async function parisId(page: Page): Promise<number> {
  const drive = (await (await page.request.get("/api/drive")).json()) as { root_folder_id: number | null };
  const root = drive.root_folder_id ?? 0;
  const items = (await (await page.request.get(`/api/browse?view=folder&folder_id=${String(root)}`)).json()) as {
    items: { id: number; kind: string; name: string }[];
  };
  const paris = items.items.find((i) => i.kind === "folder" && i.name === "Paris");
  if (!paris) throw new Error("no Paris folder");
  return paris.id;
}

test("a multi-page pdf scrolls in the viewer and beside other media", async ({ page, enter }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await enter();
  const paris = await parisId(page);
  const upload = await page.request.post(`/api/folders/${String(paris)}/upload?name=a-guide.pdf`, {
    data: makePdf(5),
    headers: { "Content-Type": "application/octet-stream" },
  });
  expect(upload.ok()).toBe(true);
  const uploaded = ((await upload.json()) as { media_id: number }).media_id;
  try {
    await viewPdf(page);
  } finally {
    await page.request.post("/api/actions/trash", { data: { media_ids: [uploaded], folder_ids: [] } });
    await page.request.put("/api/settings", { data: { focus_info_visible: true, focus_neighbors: false } });
  }
});

async function viewPdf(page: Page) {
  await page.request.put("/api/settings", { data: { focus_info_visible: false, sort_field: "name", sort_desc: false } });
  await page.reload();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Google Drive" }).click();
  await page.getByRole("gridcell", { name: "Paris", exact: true }).dblclick();
  await page.getByRole("gridcell", { name: "a-guide.pdf", exact: true }).dblclick();

  const pages = page.locator(".focus-stage .pdf-pages");
  await expect(pages.locator(".pdf-page")).toHaveCount(5);
  await expect(pages.getByRole("img", { name: "Page 1" })).toBeVisible();
  const before = await pages.evaluate((el) => el.scrollTop);
  await pages.hover();
  await page.mouse.wheel(0, 1500);
  await expect.poll(() => pages.evaluate((el) => el.scrollTop)).toBeGreaterThan(before);
  await expect(pages.getByRole("img", { name: "Page 3" })).toBeVisible();
  await page.screenshot({ path: "test-results/pdf-viewer.png" });

  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("n");
  const neighbor = page.getByRole("button", { name: "Previous: a-guide.pdf" });
  await expect(neighbor).toBeVisible();
  const side = neighbor.locator(".pdf-pages");
  await expect(side.locator(".pdf-page")).toHaveCount(5);
  await side.hover();
  await page.mouse.wheel(0, 800);
  await expect.poll(() => side.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/pdf-neighbor.png" });
  await page.keyboard.press("n");
}

test("tags open in a popup that expands level by level and remembers it", async ({ page, enter }) => {
  await enter();
  const made = async (name: string, parent: number | null) => {
    const res = await page.request.post("/api/tags", { data: { name, parent_id: parent } });
    expect(res.ok()).toBe(true);
    return ((await res.json()) as { id: number }).id;
  };
  const created: number[] = [];
  const places = await made("Places", null);
  const europe = await made("Europe", places);
  created.push(places, europe, await made("France", europe), await made("People", null));
  try {
    await browseTags(page);
  } finally {
    for (const id of created.reverse()) await page.request.delete(`/api/tags/${String(id)}`);
  }
});

async function browseTags(page: Page) {
  await page.reload();

  const sidebar = page.getByRole("navigation", { name: "Library" });
  await expect(sidebar.getByRole("button", { name: "Europe" })).toHaveCount(0);
  await sidebar.getByRole("button", { name: "Tags", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Tags" });
  await expect(dialog.getByRole("button", { name: /^Places/ })).toBeVisible();
  await expect(dialog.getByRole("button", { name: /^People/ })).toBeVisible();
  await expect(dialog.getByRole("button", { name: /^Europe/ })).toHaveCount(0);

  await dialog.getByRole("button", { name: /^Places/ }).click();
  await expect(page.getByRole("textbox", { name: "Search", exact: true })).toHaveValue(/Places/);
  await expect(dialog.getByRole("button", { name: /^Europe/ })).toBeVisible();
  await expect(dialog.getByRole("button", { name: /^France/ })).toHaveCount(0);

  await dialog.getByRole("button", { name: /^Europe/ }).click();
  await expect(page.getByRole("textbox", { name: "Search", exact: true })).toHaveValue(/Europe/);
  await expect(dialog.getByRole("button", { name: /^France/ })).toBeVisible();
  await page.screenshot({ path: "test-results/tag-browser.png" });

  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await sidebar.getByRole("button", { name: "Tags", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Tags" }).getByRole("button", { name: /^France/ })).toBeVisible();
}

test("tag editor saves changes and drag-and-drop reparents tags in settings and sidebar modal", async ({ page, enter }) => {
  await enter();
  const makeTag = async (name: string) => {
    const res = await page.request.post("/api/tags", { data: { name } });
    expect(res.ok()).toBe(true);
    return ((await res.json()) as { id: number }).id;
  };
  const alphaId = await makeTag("Alpha");
  const betaId = await makeTag("Beta");
  const gammaId = await makeTag("Gamma");
  try {
    const sidebar = page.getByRole("navigation", { name: "Library" });
    await sidebar.getByRole("button", { name: "Settings" }).click();

    const tagsRegion = page.getByRole("region", { name: "Tags" });
    const alphaRow = tagsRegion.locator(`.tag-group-head[data-tag-id="${String(alphaId)}"]`);
    await expect(alphaRow).toBeVisible();
    await alphaRow.getByRole("button", { name: "Edit" }).click();

    const editor = tagsRegion.locator("form.tag-editor");
    await editor.getByLabel("Tag name", { exact: true }).fill("AlphaRenamed");
    await editor.getByLabel("Pinned slot").selectOption("3");
    await editor.getByRole("button", { name: "Save" }).click();

    await expect(tagsRegion.getByRole("status")).toHaveText("Saved tag AlphaRenamed");
    await expect(editor).toHaveCount(0);
    await expect(tagsRegion.locator(`.tag-group-head[data-tag-id="${String(alphaId)}"]`)).toContainText("AlphaRenamed");
    await expect(tagsRegion.locator(`.tag-group-head[data-tag-id="${String(alphaId)}"] kbd`)).toHaveText("3");

    const betaRow = tagsRegion.locator(`.tag-group-head[data-tag-id="${String(betaId)}"]`);
    await betaRow.dragTo(tagsRegion.locator(`.tag-group-head[data-tag-id="${String(alphaId)}"]`));
    await expect(tagsRegion.getByRole("status")).toHaveText("Moved Beta under AlphaRenamed");

    await expect
      .poll(async () => {
        const res = (await (await page.request.get("/api/tags")).json()) as { tags: { id: number; path: string }[] };
        return res.tags.find((t) => t.id === betaId)?.path;
      })
      .toBe("AlphaRenamed/Beta");

    await sidebar.getByRole("button", { name: "Tags", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Tags" });
    const modalGamma = dialog.locator(`.tag-browser-row[data-tag-id="${String(gammaId)}"]`);
    const modalAlpha = dialog.locator(`.tag-browser-row[data-tag-id="${String(alphaId)}"]`);
    await expect(modalGamma).toBeVisible();
    await modalGamma.dragTo(modalAlpha);

    await expect
      .poll(async () => {
        const res = (await (await page.request.get("/api/tags")).json()) as { tags: { id: number; path: string }[] };
        return res.tags.find((t) => t.id === gammaId)?.path;
      })
      .toBe("AlphaRenamed/Gamma");
    await expect(dialog.locator(`.tag-browser-row[data-tag-id="${String(gammaId)}"]`)).toBeVisible();
  } finally {
    for (const id of [gammaId, betaId, alphaId]) {
      await page.request.delete(`/api/tags/${String(id)}`);
    }
  }
});
