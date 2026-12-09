import { afterEach, describe, expect, it, vi } from "vitest";
import { fileUrl, requestThumbOnInteraction, requestThumbs, thumbUrl, videoPlaybackUrl, wantsThumb } from "./media";
import type { MediaItem } from "./types";

const sent = vi.hoisted(() => [] as unknown[]);
vi.mock("../api", () => ({
  send: (_method: string, _path: string, body: unknown) => {
    sent.push(body);
    return Promise.resolve();
  },
}));

function makeMedia(overrides: Partial<MediaItem> = {}): MediaItem {
  return {
    kind: "media",
    key: "m:1",
    id: 1,
    name: "photo.jpg",
    type: "image",
    ext: "jpg",
    width: 100,
    height: 100,
    duration_ms: null,
    size_bytes: 1000,
    mtime: 1_700_000_000_000,
    taken_at: null,
    status: "ok",
    error: null,
    folder_id: 1,
    tag_count: 0,
    important: false,
    location: "local",
    has_thumb: false,
    ...overrides,
  };
}

describe("media helpers", () => {
  it("builds thumbnail and file URLs", () => {
    expect(thumbUrl(makeMedia({ id: 99 }))).toBe("/api/media/99/thumb");
    expect(fileUrl(99)).toBe("/api/media/99/file");
  });

  it("plays browser-native videos from the original file and others from the proxy stream", () => {
    expect(videoPlaybackUrl(3, "mp4")).toBe("/api/media/3/file");
    expect(videoPlaybackUrl(3, "MOV")).toBe("/api/media/3/file");
    expect(videoPlaybackUrl(3, "mkv")).toBe("/api/media/3/stream");
    expect(videoPlaybackUrl(3, "avi")).toBe("/api/media/3/stream");
  });

  it("requests thumbs only for ready images and videos without one", () => {
    expect(wantsThumb(makeMedia({ type: "image", status: "ok", has_thumb: false }))).toBe(true);
    expect(wantsThumb(makeMedia({ type: "video", status: "ok", has_thumb: false }))).toBe(true);

    expect(wantsThumb(makeMedia({ type: "image", status: "ok", has_thumb: true }))).toBe(false);
    expect(wantsThumb(makeMedia({ type: "image", status: "pending", has_thumb: false }))).toBe(false);
    expect(wantsThumb(makeMedia({ type: "image", status: "error", has_thumb: false }))).toBe(false);
    expect(wantsThumb(makeMedia({ type: "image", status: "missing", has_thumb: false }))).toBe(false);
    expect(wantsThumb(makeMedia({ type: "zip", status: "ok", has_thumb: false }))).toBe(false);
    expect(wantsThumb(makeMedia({ type: "other", status: "ok", has_thumb: false }))).toBe(false);
  });

  describe("archived items that load on demand", () => {
    afterEach(() => {
      vi.useRealTimers();
      vi.unstubAllGlobals();
      sent.length = 0;
    });

    it("are skipped by background thumbnail requests and fetched only on interaction", () => {
      vi.useFakeTimers();
      vi.stubGlobal("window", globalThis);
      const archived = makeMedia({ id: 41, key: "m:41", defer_load: true });
      expect(wantsThumb(archived)).toBe(false);

      requestThumbs([archived, makeMedia({ id: 42, key: "m:42" })], 0);
      vi.advanceTimersByTime(200);
      expect(sent).toEqual([{ ids: [42] }]);

      requestThumbOnInteraction(archived, 0);
      vi.advanceTimersByTime(200);
      expect(sent).toEqual([{ ids: [42] }, { ids: [41] }]);
    });
  });
});
