import { describe, expect, it } from "vitest";
import { isFocusableMedia, mediaIndices, mediaPosition, stepMedia } from "./mediaSequence";
import type { Item, MediaItem } from "./types";

function media(id: number, type: MediaItem["type"] = "image"): MediaItem {
  return {
    kind: "media",
    key: `m:${String(id)}`,
    id,
    name: `${String(id)}.jpg`,
    type,
    ext: "jpg",
    width: 100,
    height: 100,
    duration_ms: null,
    size_bytes: 1,
    mtime: 0,
    taken_at: null,
    status: "ok",
    error: null,
    folder_id: 1,
    tag_count: 0,
    important: false,
    location: "local",
    has_thumb: true,
    is_duplicate: false,
    archived: false,
    defer_load: false,
  };
}

function folder(id: number): Item {
  return {
    kind: "folder",
    key: `f:${String(id)}`,
    id,
    name: `folder${String(id)}`,
    unavailable: false,
    important: false,
    tag_count: 0,
  };
}

describe("mediaSequence", () => {
  const items = [media(1), folder(2), media(3), media(4, "zip"), media(5), folder(6)];

  it("isFocusableMedia skips folders and zips", () => {
    expect(isFocusableMedia(items[0])).toBe(true);
    expect(isFocusableMedia(items[1])).toBe(false);
    expect(isFocusableMedia(items[3])).toBe(false);
    expect(isFocusableMedia(items[4])).toBe(true);
  });

  it("mediaIndices returns only focusable media", () => {
    expect(mediaIndices(items, items.length)).toEqual([0, 2, 4]);
  });

  it("stepMedia wraps and skips non-media", () => {
    const idxs = mediaIndices(items, items.length);
    expect(stepMedia(idxs, 0, 1)).toBe(2);
    expect(stepMedia(idxs, 2, 1)).toBe(4);
    expect(stepMedia(idxs, 4, 1)).toBe(0);
    expect(stepMedia(idxs, 0, -1)).toBe(4);
  });

  it("mediaPosition is 1-based in the media sequence", () => {
    const idxs = mediaIndices(items, items.length);
    expect(mediaPosition(idxs, 2)).toEqual({ n: 2, m: 3 });
    expect(mediaPosition(idxs, 1)).toEqual({ n: 0, m: 3 });
  });
});
