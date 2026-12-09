import { describe, expect, it } from "vitest";
import { clampTrim, clipFrameAt, insertionIndex, sceneAt } from "./timelineModel";
import type { ProjectClip, ProjectSlide } from "./types";

function clip(id: number, start: number, duration: number, inPoint = 0): ProjectClip {
  return {
    id,
    panel_id: 1,
    position: id,
    media_id: id,
    media: { id, name: `c${String(id)}.mp4`, type: "video", ext: "mp4", duration: 60, width: 1, height: 1, has_thumb: true },
    source_deleted: false,
    in_point: inPoint,
    out_point: inPoint + duration,
    image_duration: null,
    muted: false,
    start,
    duration,
  };
}

const slides = [{ start: 0 }, { start: 10 }, { start: 25 }] as unknown as ProjectSlide[];

describe("sceneAt", () => {
  it("finds the scene and the time inside it", () => {
    expect(sceneAt({ slides, total_duration: 30 }, 0)?.index).toBe(0);
    expect(sceneAt({ slides, total_duration: 30 }, 12)).toMatchObject({ index: 1, local: 2 });
    expect(sceneAt({ slides, total_duration: 30 }, 25)?.index).toBe(2);
    expect(sceneAt({ slides, total_duration: 30 }, 99)).toMatchObject({ index: 2, local: 5 });
    expect(sceneAt({ slides: [], total_duration: 0 }, 1)).toBeNull();
  });
});

describe("clipFrameAt", () => {
  const panel = { clips: [clip(1, 0, 4, 10), clip(2, 4, 6, 0)] };

  it("maps scene time to the clip and its source frame", () => {
    expect(clipFrameAt(panel, 1)).toMatchObject({ clip: { id: 1 }, sourceTime: 11, held: false });
    expect(clipFrameAt(panel, 4)).toMatchObject({ clip: { id: 2 }, sourceTime: 0 });
    expect(clipFrameAt(panel, 7.5)).toMatchObject({ clip: { id: 2 }, sourceTime: 3.5 });
  });

  it("holds the last frame after the track ends", () => {
    expect(clipFrameAt(panel, 30)).toMatchObject({ clip: { id: 2 }, sourceTime: 6, held: true });
    expect(clipFrameAt({ clips: [] }, 0)).toBeNull();
  });
});

describe("insertionIndex", () => {
  const clips = [clip(1, 0, 4), clip(2, 4, 6)];
  it("drops before the clip whose middle is past the pointer", () => {
    expect(insertionIndex(clips, 1)).toBe(0);
    expect(insertionIndex(clips, 3)).toBe(1);
    expect(insertionIndex(clips, 8)).toBe(2);
  });
});

describe("clampTrim", () => {
  const current = { in_point: 2, out_point: 8 };
  it("keeps the handles inside the source and apart", () => {
    expect(clampTrim("in", -1, current, 10)).toEqual({ in_point: 0, out_point: 8 });
    expect(clampTrim("in", 9, current, 10)).toEqual({ in_point: 7.9, out_point: 8 });
    expect(clampTrim("out", 12, current, 10)).toEqual({ in_point: 2, out_point: 10 });
    expect(clampTrim("out", 1, current, 10).out_point).toBeCloseTo(2.1);
  });
});
