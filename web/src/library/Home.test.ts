import { describe, expect, it } from "vitest";
import { onlyOfType, resolveNextImportant, withResumed } from "./Home";
import type { BatchJob, Item, MediaItem } from "./types";

describe("resolveNextImportant", () => {
  const noLookup = () => undefined;

  it("uses explicit nextImportant when provided", () => {
    const targets = { media_ids: [5], folder_ids: [] };
    expect(resolveNextImportant(targets, true, false, { important: false }, noLookup)).toBe(false);
    expect(resolveNextImportant(targets, true, true, { important: true }, noLookup)).toBe(true);
  });

  it("toggles from focusItem for selection-based bulk actions", () => {
    const targets = { media_ids: [1, 2], folder_ids: [] };
    expect(resolveNextImportant(targets, false, undefined, { important: false }, noLookup)).toBe(true);
    expect(resolveNextImportant(targets, false, undefined, { important: true }, noLookup)).toBe(false);
    expect(resolveNextImportant(targets, false, undefined, undefined, noLookup)).toBe(true);
  });

  it("derives current state from target lookup when explicit targets omit nextImportant", () => {
    const items: Record<string, { important: boolean }> = {
      "m:5": { important: true },
      "f:9": { important: true },
      "m:6": { important: false },
    };
    const lookup = (key: string) => items[key];

    expect(resolveNextImportant({ media_ids: [5], folder_ids: [] }, true, undefined, { important: false }, lookup)).toBe(
      false,
    );
    expect(resolveNextImportant({ media_ids: [6], folder_ids: [] }, true, undefined, { important: true }, lookup)).toBe(
      true,
    );
    expect(resolveNextImportant({ media_ids: [], folder_ids: [9] }, true, undefined, undefined, lookup)).toBe(false);
    expect(resolveNextImportant({ media_ids: [99], folder_ids: [] }, true, undefined, undefined, lookup)).toBe(true);
  });
});

describe("onlyOfType", () => {
  const media = (id: number, type: MediaItem["type"]) => ({ kind: "media", id, key: `m:${String(id)}`, type }) as MediaItem;
  const folder = { kind: "folder", id: 9, key: "f:9" } as Item;

  it("returns every item when all are zip archives", () => {
    expect(onlyOfType([media(1, "zip"), media(2, "zip")], "zip").map((z) => z.id)).toEqual([1, 2]);
  });

  it("returns nothing when any item is not a zip, is a folder, or is not loaded", () => {
    expect(onlyOfType([media(1, "zip"), media(2, "image")], "zip")).toEqual([]);
    expect(onlyOfType([media(1, "zip"), folder], "zip")).toEqual([]);
    expect(onlyOfType([media(1, "zip"), undefined], "zip")).toEqual([]);
    expect(onlyOfType([], "zip")).toEqual([]);
  });

  it("picks pdfs the same way", () => {
    expect(onlyOfType([media(1, "pdf"), media(2, "pdf")], "pdf").map((z) => z.id)).toEqual([1, 2]);
    expect(onlyOfType([media(1, "pdf"), media(2, "zip")], "pdf")).toEqual([]);
  });
});

describe("withResumed", () => {
  const job = (id: string, resumed: boolean) => ({ id, kind: "import", resumed }) as BatchJob;

  it("follows jobs the server continued after unlocking, once each", () => {
    const tracked = withResumed([], [job("a", true), job("b", false)]);
    expect(tracked.map((t) => t.id)).toEqual(["a"]);
    expect(withResumed(tracked, [job("a", true)])).toBe(tracked);
  });
});
