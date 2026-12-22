import { describe, expect, it } from "vitest";
import { playbackPlan, syncStep, type VideoState, type VideoTarget } from "./playbackSync";
import type { ProjectClip, ProjectPanel, ProjectSlide } from "./types";

function clip(id: number, start: number, duration: number, inPoint = 0, type = "video"): ProjectClip {
  return {
    id,
    panel_id: 1,
    position: id,
    media_id: id,
    media: { id, name: `c${String(id)}`, type, ext: "mp4", duration: 60, width: 1, height: 1, has_thumb: true },
    source_deleted: false,
    in_point: inPoint,
    out_point: inPoint + duration,
    image_duration: null,
    muted: false,
    start,
    duration,
  };
}

function slide(id: number, start: number, clips: ProjectClip[]): ProjectSlide {
  return { id, start, panels: [{ id, clips } as unknown as ProjectPanel] } as unknown as ProjectSlide;
}

const project = {
  total_duration: 14,
  slides: [slide(1, 0, [clip(1, 0, 4, 10), clip(2, 4, 2, 0, "image"), clip(3, 6, 4, 5)]), slide(2, 10, [clip(4, 0, 4, 20)])],
};

describe("playbackPlan", () => {
  it("shows the current clip and quietly loads the next clip and the next scene", () => {
    const plan = playbackPlan(project, 1);
    expect(plan?.layers.map((l) => [l.slide.id, l.current, l.panels[0]?.clips.map((c) => [c.clip.id, c.visible])])).toEqual([
      [1, true, [[1, true], [2, false]]],
      [2, false, [[4, false]]],
    ]);
    expect(plan?.videos).toEqual([
      { clipId: 1, expected: 11, role: "active", timelineStart: 0, inPoint: 10 },
      { clipId: 4, expected: 20, role: "cued", timelineStart: 10, inPoint: 20 },
    ]);
  });

  it("cues a video that follows an image at its in point", () => {
    expect(playbackPlan(project, 5)?.videos.find((v) => v.clipId === 3)).toMatchObject({ role: "cued", expected: 5 });
  });

  it("loads nothing past the last scene", () => {
    expect(playbackPlan(project, 12)?.layers).toHaveLength(1);
  });
});

const target: VideoTarget = { clipId: 1, expected: 11, role: "active", timelineStart: 0, inPoint: 10 };
const ready: VideoState = { readyState: 4, seeking: false, paused: false, ended: false, currentTime: 11 };
const base = { t: 1, delta: 0.016, total: 14, playing: true, videos: [target] };

function step(state: Partial<VideoState> | null, overrides: Partial<typeof base> = {}) {
  const states = new Map<number, VideoState>(state ? [[1, { ...ready, ...state }]] : []);
  return syncStep({ ...base, ...overrides, states });
}

describe("syncStep", () => {
  it("follows the playing video's own clock instead of the wall clock", () => {
    const r = step({ currentTime: 11.04 });
    expect(r).toMatchObject({ waiting: false, seek: [] });
    expect(r.t).toBeCloseTo(1.04);
  });

  it("holds the clock still while the video buffers, instead of seeking it again", () => {
    for (const state of [{ readyState: 2 }, { seeking: true }, null]) {
      const r = step(state);
      expect(r.t).toBe(1);
      expect(r.waiting).toBe(true);
      expect(r.seek).toEqual([]);
    }
    expect(step({ readyState: 2 }).pause).toEqual([1]);
  });

  it("seeks a video that is out of step, then waits for it", () => {
    expect(step({ currentTime: 3 })).toMatchObject({ t: 1, waiting: true, seek: [[1, 11]] });
  });

  it("starts a ready paused video and advances on the wall clock for that frame", () => {
    const r = step({ paused: true });
    expect(r.play).toEqual([1]);
    expect(r.t).toBeCloseTo(1.016);
  });

  it("keeps cued and held videos paused on their frame without blocking playback", () => {
    const cued: VideoTarget = { clipId: 2, expected: 5, role: "cued", timelineStart: 6, inPoint: 5 };
    const states = new Map<number, VideoState>([
      [1, ready],
      [2, { ...ready, currentTime: 0, readyState: 1 }],
    ]);
    const r = syncStep({ ...base, videos: [target, cued], states });
    expect(r).toMatchObject({ waiting: false, seek: [[2, 5]], pause: [2] });
  });

  it("seeks precisely while paused so scrubbing shows the right frame", () => {
    expect(step({ paused: true, currentTime: 11.1 }, { playing: false })).toMatchObject({ t: 1, seek: [[1, 11]], play: [] });
  });

  it("finishes at the end of the timeline", () => {
    const last: VideoTarget = { clipId: 1, expected: 23.9, role: "active", timelineStart: 10, inPoint: 20 };
    expect(step({ currentTime: 24.05 }, { t: 13.9, videos: [last] })).toMatchObject({ t: 14, finished: true });
  });
});
