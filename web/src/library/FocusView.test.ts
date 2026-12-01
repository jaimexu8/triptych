import { describe, expect, it } from "vitest";
import { mediaSource } from "./FocusView";
import type { MediaInfo } from "./types";

function makeInfo(id: number, view: MediaInfo["view"]): MediaInfo {
  return {
    id,
    name: "sample.jpg",
    path: "/library/sample.jpg",
    rel_path: "sample.jpg",
    type: "image",
    ext: "jpg",
    width: 800,
    height: 600,
    duration_ms: null,
    size_bytes: 1024,
    mtime: 1_700_000_000_000,
    taken_at: null,
    camera: null,
    status: "ok",
    error: null,
    folder_id: 1,
    breadcrumb: [],
    tags: [],
    important: false,
    importance_reason: null,
    view,
  };
}

describe("mediaSource", () => {
  it("returns display endpoint for display view", () => {
    expect(mediaSource(makeInfo(42, "display"))).toBe("/api/media/42/display");
  });

  it("returns stream endpoint for stream view", () => {
    expect(mediaSource(makeInfo(7, "stream"))).toBe("/api/media/7/stream");
  });

  it("returns raw file endpoint for image, video, and none views", () => {
    expect(mediaSource(makeInfo(1, "image"))).toBe("/api/media/1/file");
    expect(mediaSource(makeInfo(2, "video"))).toBe("/api/media/2/file");
    expect(mediaSource(makeInfo(3, "none"))).toBe("/api/media/3/file");
  });
});
