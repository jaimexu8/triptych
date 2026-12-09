import type { Project, ProjectClip, ProjectPanel, ProjectSlide } from "./types";

export const MIN_CLIP_SECONDS = 0.1;

export interface SceneAt {
  slide: ProjectSlide;
  index: number;
  local: number;
}

export function sceneAt(project: Pick<Project, "slides" | "total_duration">, t: number): SceneAt | null {
  const { slides } = project;
  if (slides.length === 0) return null;
  const clamped = Math.max(0, Math.min(t, project.total_duration));
  for (let i = slides.length - 1; i >= 0; i--) {
    const slide = slides[i];
    if (slide && clamped >= slide.start - 1e-9) return { slide, index: i, local: clamped - slide.start };
  }
  const first = slides[0];
  return first ? { slide: first, index: 0, local: 0 } : null;
}

export interface ClipFrame {
  clip: ProjectClip;
  offset: number;
  sourceTime: number;
  held: boolean;
}

export function clipFrameAt(panel: Pick<ProjectPanel, "clips">, local: number): ClipFrame | null {
  const { clips } = panel;
  const last = clips[clips.length - 1];
  if (!last) return null;
  const found = clips.find((c) => local < c.start + c.duration - 1e-9) ?? last;
  const held = found === last && local >= last.start + last.duration - 1e-9;
  const offset = Math.max(0, Math.min(local - found.start, found.duration));
  return { clip: found, offset, sourceTime: found.in_point + offset, held };
}

export function insertionIndex(clips: readonly Pick<ProjectClip, "start" | "duration">[], local: number): number {
  const idx = clips.findIndex((c) => local < c.start + c.duration / 2);
  return idx < 0 ? clips.length : idx;
}

export function clipEnd(clip: Pick<ProjectClip, "in_point" | "out_point" | "media">): number | null {
  return clip.out_point ?? clip.media?.duration ?? null;
}

export function clampTrim(
  edge: "in" | "out",
  value: number,
  current: { in_point: number; out_point: number },
  sourceDuration: number,
): { in_point: number; out_point: number } {
  if (edge === "in") {
    const inPoint = Math.max(0, Math.min(value, current.out_point - MIN_CLIP_SECONDS));
    return { in_point: inPoint, out_point: current.out_point };
  }
  const outPoint = Math.min(sourceDuration, Math.max(value, current.in_point + MIN_CLIP_SECONDS));
  return { in_point: current.in_point, out_point: outPoint };
}

export function findClip(project: Project, clipId: number): { clip: ProjectClip; panel: ProjectPanel; slide: ProjectSlide } | null {
  for (const slide of project.slides) {
    for (const panel of slide.panels) {
      const clip = panel.clips.find((c) => c.id === clipId);
      if (clip) return { clip, panel, slide };
    }
  }
  return null;
}
