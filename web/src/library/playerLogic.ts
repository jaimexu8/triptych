import type { ProjectPanel } from "./types";

export interface PlaybackState {
  slideIndex: number;
  entrySeq: number;
  elapsed: number;
  outgoingSlideIndex: number | null;
  outgoingEntrySeq: number | null;
  transitionElapsed: number;
  finishedPanelIds: readonly number[];
}

export function createPlaybackState(slideIndex: number): PlaybackState {
  return {
    slideIndex,
    entrySeq: 0,
    elapsed: 0,
    outgoingSlideIndex: null,
    outgoingEntrySeq: null,
    transitionElapsed: 0,
    finishedPanelIds: [],
  };
}

export function clampCrossfadeSec(crossfadeSec: number): number {
  if (!Number.isFinite(crossfadeSec)) return 0;
  return Math.min(1, Math.max(0, crossfadeSec));
}

export function markPanelFinished(
  state: PlaybackState,
  entrySeq: number,
  panelId: number,
): PlaybackState {
  if (state.entrySeq !== entrySeq || state.finishedPanelIds.includes(panelId)) {
    return state;
  }
  return {
    ...state,
    finishedPanelIds: [...state.finishedPanelIds, panelId],
  };
}

export interface VideoBounds {
  start: number;
  end: number | null;
}

export interface VideoPlaybackDecision {
  seekTo: number | null;
  shouldPause: boolean;
  isFinished: boolean;
}

export interface CrossfadeOpacities {
  incoming: number;
  outgoing: number;
  active: boolean;
}

export function advancePlayback(
  state: PlaybackState,
  deltaSec: number,
  slideDuration: number,
  slideCount: number,
  crossfadeSec: number,
): PlaybackState {
  if (slideCount <= 0 || deltaSec <= 0) return state;
  const safeDuration = Math.max(0.1, slideDuration);
  const safeCrossfade = clampCrossfadeSec(crossfadeSec);
  const nextElapsed = state.elapsed + deltaSec;
  const nextTransition = state.outgoingSlideIndex !== null ? state.transitionElapsed + deltaSec : 0;

  if (nextElapsed >= safeDuration) {
    const nextSlideIndex = state.slideIndex + 1 < slideCount ? state.slideIndex + 1 : 0;
    const useCrossfade = safeCrossfade > 0 && slideCount > 1;
    return {
      slideIndex: nextSlideIndex,
      entrySeq: state.entrySeq + 1,
      elapsed: 0,
      outgoingSlideIndex: useCrossfade ? state.slideIndex : null,
      outgoingEntrySeq: useCrossfade ? state.entrySeq : null,
      transitionElapsed: 0,
      finishedPanelIds: [],
    };
  }

  const keepOutgoing =
    state.outgoingSlideIndex !== null && safeCrossfade > 0 && nextTransition < safeCrossfade;
  return {
    ...state,
    elapsed: nextElapsed,
    outgoingSlideIndex: keepOutgoing ? state.outgoingSlideIndex : null,
    outgoingEntrySeq: keepOutgoing ? state.outgoingEntrySeq : null,
    transitionElapsed: keepOutgoing ? nextTransition : 0,
  };
}

export function jumpToSlide(
  state: PlaybackState,
  targetSlideIndex: number,
  slideCount: number,
  crossfadeSec: number,
): PlaybackState {
  if (slideCount <= 0) return state;
  const normalized = ((targetSlideIndex % slideCount) + slideCount) % slideCount;
  const safeCrossfade = clampCrossfadeSec(crossfadeSec);
  const useCrossfade = safeCrossfade > 0 && normalized !== state.slideIndex;
  return {
    slideIndex: normalized,
    entrySeq: state.entrySeq + 1,
    elapsed: 0,
    outgoingSlideIndex: useCrossfade ? state.slideIndex : null,
    outgoingEntrySeq: useCrossfade ? state.entrySeq : null,
    transitionElapsed: 0,
    finishedPanelIds: [],
  };
}

export function computeCrossfadeOpacities(
  outgoingSlideIndex: number | null,
  transitionElapsed: number,
  crossfadeSec: number,
): CrossfadeOpacities {
  const clampedCrossfade = clampCrossfadeSec(crossfadeSec);
  if (outgoingSlideIndex === null || clampedCrossfade <= 0 || transitionElapsed >= clampedCrossfade) {
    return { incoming: 1, outgoing: 0, active: false };
  }
  const progress = Math.max(0, Math.min(1, transitionElapsed / clampedCrossfade));
  return {
    incoming: progress,
    outgoing: 1 - progress,
    active: true,
  };
}

export function resolveVideoBounds(
  panel: Pick<ProjectPanel, "in_point" | "out_point" | "media">,
  elementDuration?: number | null,
): VideoBounds {
  const start = Math.max(0, panel.in_point ?? 0);
  const rawMediaDur = panel.media?.duration ?? (elementDuration && Number.isFinite(elementDuration) ? elementDuration : null);
  let end: number | null = null;
  if (panel.out_point !== null) {
    end = Math.max(start, panel.out_point);
    if (rawMediaDur !== null && rawMediaDur > 0) {
      end = Math.min(end, rawMediaDur);
    }
  } else if (rawMediaDur !== null && rawMediaDur > 0) {
    end = rawMediaDur;
  }
  return { start, end };
}

export function evaluateVideoPlayback(
  panel: Pick<ProjectPanel, "in_point" | "out_point" | "loop" | "media">,
  currentTime: number,
  ended: boolean,
  elementDuration?: number | null,
): VideoPlaybackDecision {
  const { start, end } = resolveVideoBounds(panel, elementDuration);
  const reachedOut = end !== null && currentTime >= end - 0.02;

  if (ended || reachedOut) {
    if (panel.loop) {
      return { seekTo: start, shouldPause: false, isFinished: false };
    }
    return { seekTo: end, shouldPause: true, isFinished: true };
  }

  if (currentTime < start - 0.02) {
    return { seekTo: start, shouldPause: false, isFinished: false };
  }

  return { seekTo: null, shouldPause: false, isFinished: false };
}

export interface AudioPanelInput {
  id: number;
  panel_index: number;
  geometry: { x: number; y: number };
  isVideo: boolean;
  unmuted: boolean;
  loop: boolean;
  startedAt?: number;
  isFinished: boolean;
}

export interface AudioArbitrationResult {
  primaryPanelId: number | null;
  audiblePanelIds: Set<number>;
}

export function arbitrateAudio(panels: readonly AudioPanelInput[]): AudioArbitrationResult {
  const activeVideos = panels
    .filter((p) => p.isVideo && (!p.isFinished || p.loop))
    .sort((a, b) => {
      const startDiff = (a.startedAt ?? 0) - (b.startedAt ?? 0);
      if (Math.abs(startDiff) > 1e-6) return startDiff;
      const xDiff = a.geometry.x - b.geometry.x;
      if (Math.abs(xDiff) > 1e-4) return xDiff;
      const yDiff = a.geometry.y - b.geometry.y;
      if (Math.abs(yDiff) > 1e-4) return yDiff;
      return a.panel_index - b.panel_index;
    });

  const primaryPanelId = activeVideos[0]?.id ?? null;
  const audiblePanelIds = new Set<number>();

  if (primaryPanelId !== null) {
    audiblePanelIds.add(primaryPanelId);
  }
  for (const p of activeVideos) {
    if (p.unmuted) {
      audiblePanelIds.add(p.id);
    }
  }

  return { primaryPanelId, audiblePanelIds };
}
