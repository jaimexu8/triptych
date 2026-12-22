import { clipFrameAt, sceneAt } from "./timelineModel";
import type { Project, ProjectClip, ProjectPanel, ProjectSlide } from "./types";

export const PLAYING_DRIFT = 0.3;
export const PAUSED_DRIFT = 0.04;
const HAVE_METADATA = 1;
const HAVE_FUTURE_DATA = 3;

export interface MountedClip {
  clip: ProjectClip;
  visible: boolean;
}

export interface PlanLayer {
  slide: ProjectSlide;
  current: boolean;
  panels: { panel: ProjectPanel; clips: MountedClip[] }[];
}

export interface VideoTarget {
  clipId: number;
  expected: number;
  role: "active" | "held" | "cued";
  timelineStart: number;
  inPoint: number;
}

export interface PlaybackPlan {
  sceneIndex: number;
  layers: PlanLayer[];
  videos: VideoTarget[];
}

function isVideo(clip: ProjectClip): boolean {
  return clip.media?.type === "video";
}

export function playbackPlan(project: Pick<Project, "slides" | "total_duration">, t: number): PlaybackPlan | null {
  const at = sceneAt(project, t);
  if (!at) return null;
  const layers: PlanLayer[] = [];
  const videos: VideoTarget[] = [];
  const cue = (clip: ProjectClip, slide: ProjectSlide) => {
    if (isVideo(clip)) {
      videos.push({ clipId: clip.id, expected: clip.in_point, role: "cued", timelineStart: slide.start + clip.start, inPoint: clip.in_point });
    }
  };

  layers.push({
    slide: at.slide,
    current: true,
    panels: at.slide.panels.map((panel) => {
      const frame = clipFrameAt(panel, at.local);
      if (!frame) return { panel, clips: [] };
      const clips: MountedClip[] = [{ clip: frame.clip, visible: true }];
      if (isVideo(frame.clip)) {
        videos.push({
          clipId: frame.clip.id,
          expected: frame.sourceTime,
          role: frame.held ? "held" : "active",
          timelineStart: at.slide.start + frame.clip.start,
          inPoint: frame.clip.in_point,
        });
      }
      const following = panel.clips[panel.clips.indexOf(frame.clip) + 1];
      if (following) {
        clips.push({ clip: following, visible: false });
        cue(following, at.slide);
      }
      return { panel, clips };
    }),
  });

  const nextSlide = project.slides[at.index + 1];
  if (nextSlide) {
    layers.push({
      slide: nextSlide,
      current: false,
      panels: nextSlide.panels.map((panel) => {
        const first = panel.clips[0];
        if (!first) return { panel, clips: [] };
        cue(first, nextSlide);
        return { panel, clips: [{ clip: first, visible: false }] };
      }),
    });
  }
  return { sceneIndex: at.index, layers, videos };
}

export interface VideoState {
  readyState: number;
  seeking: boolean;
  paused: boolean;
  ended: boolean;
  currentTime: number;
}

export interface SyncInput {
  t: number;
  delta: number;
  total: number;
  playing: boolean;
  videos: readonly VideoTarget[];
  states: ReadonlyMap<number, VideoState>;
}

export interface SyncResult {
  t: number;
  waiting: boolean;
  finished: boolean;
  seek: [number, number][];
  play: number[];
  pause: number[];
}

export function syncStep({ t, delta, total, playing, videos, states }: SyncInput): SyncResult {
  const result: SyncResult = { t, waiting: false, finished: false, seek: [], play: [], pause: [] };
  const tolerance = playing ? PLAYING_DRIFT : PAUSED_DRIFT;
  const ready: VideoTarget[] = [];
  let leader: number | null = null;

  for (const target of videos) {
    const state = states.get(target.clipId);
    const blocking = target.role === "active";
    if (!state || state.readyState < HAVE_METADATA) {
      if (blocking) result.waiting = true;
      continue;
    }
    if (target.role !== "active") {
      if (!state.paused) result.pause.push(target.clipId);
      if (!state.seeking && Math.abs(state.currentTime - target.expected) > PAUSED_DRIFT) result.seek.push([target.clipId, target.expected]);
      continue;
    }
    if (state.seeking) {
      result.waiting = true;
      continue;
    }
    if (Math.abs(state.currentTime - target.expected) > tolerance) {
      result.seek.push([target.clipId, target.expected]);
      result.waiting = true;
      continue;
    }
    ready.push(target);
    if (playing && state.readyState < HAVE_FUTURE_DATA) {
      result.waiting = true;
      continue;
    }
    if (leader === null && !state.paused && !state.ended) leader = target.timelineStart + (state.currentTime - target.inPoint);
  }

  const run = playing && !result.waiting;
  for (const target of videos) {
    if (target.role !== "active") continue;
    const state = states.get(target.clipId);
    if (!state || state.readyState < HAVE_METADATA) continue;
    if (run && state.paused && !state.ended && ready.includes(target)) result.play.push(target.clipId);
    else if (!run && !state.paused) result.pause.push(target.clipId);
  }

  if (run) {
    const next = leader !== null ? Math.max(t, leader) : t + delta;
    if (next >= total) {
      result.t = total;
      result.finished = true;
    } else {
      result.t = next;
    }
  }
  return result;
}
