import { describe, expect, it } from "vitest";
import {
  advancePlayback,
  arbitrateAudio,
  computeCrossfadeOpacities,
  evaluateVideoPlayback,
  jumpToSlide,
  resolveVideoBounds,
  type AudioPanelInput,
  type PlaybackState,
} from "./playerLogic";

describe("playerLogic", () => {
  describe("advancePlayback & jumpToSlide", () => {
    it("advances elapsed time without changing slide before duration", () => {
      const init: PlaybackState = { slideIndex: 0, elapsed: 0, outgoingSlideIndex: null, transitionElapsed: 0 };
      const next = advancePlayback(init, 0.5, 5, 3, 0);
      expect(next).toEqual({ slideIndex: 0, elapsed: 0.5, outgoingSlideIndex: null, transitionElapsed: 0 });
    });

    it("advances slide cleanly and wraps around without double-advancing", () => {
      const state: PlaybackState = { slideIndex: 0, elapsed: 4.9, outgoingSlideIndex: null, transitionElapsed: 0 };
      const advanced = advancePlayback(state, 0.2, 5, 2, 0);
      expect(advanced.slideIndex).toBe(1);
      expect(advanced.elapsed).toBe(0);
      expect(advanced.outgoingSlideIndex).toBeNull();

      // Re-invoking with the same input (StrictMode purity check) produces identical output
      const repeated = advancePlayback(state, 0.2, 5, 2, 0);
      expect(repeated).toEqual(advanced);

      const wrapped = advancePlayback({ ...advanced, elapsed: 4.9 }, 0.2, 5, 2, 0);
      expect(wrapped.slideIndex).toBe(0);
      expect(wrapped.elapsed).toBe(0);
    });

    it("tracks outgoing slide when crossfade is enabled and clears after crossfade finishes", () => {
      const s0: PlaybackState = { slideIndex: 0, elapsed: 4.95, outgoingSlideIndex: null, transitionElapsed: 0 };
      const s1 = advancePlayback(s0, 0.1, 5, 3, 0.6);
      expect(s1).toEqual({ slideIndex: 1, elapsed: 0, outgoingSlideIndex: 0, transitionElapsed: 0 });

      const s2 = advancePlayback(s1, 0.3, 5, 3, 0.6);
      expect(s2.outgoingSlideIndex).toBe(0);
      expect(s2.transitionElapsed).toBeCloseTo(0.3, 6);

      const s3 = advancePlayback(s2, 0.4, 5, 3, 0.6);
      expect(s3.outgoingSlideIndex).toBeNull();
      expect(s3.transitionElapsed).toBe(0);
    });

    it("jumps slides with wrap-around", () => {
      const s0: PlaybackState = { slideIndex: 0, elapsed: 2, outgoingSlideIndex: null, transitionElapsed: 0 };
      const prev = jumpToSlide(s0, -1, 3, 0.5);
      expect(prev.slideIndex).toBe(2);
      expect(prev.outgoingSlideIndex).toBe(0);
      expect(prev.elapsed).toBe(0);
    });
  });

  describe("computeCrossfadeOpacities", () => {
    it("is disabled when crossfade is 0 or no outgoing slide", () => {
      expect(computeCrossfadeOpacities(null, 0.2, 0.5)).toEqual({ incoming: 1, outgoing: 0, active: false });
      expect(computeCrossfadeOpacities(0, 0.2, 0)).toEqual({ incoming: 1, outgoing: 0, active: false });
    });

    it("interpolates incoming and outgoing opacities over 0..crossfadeSec", () => {
      const mid = computeCrossfadeOpacities(0, 0.25, 0.5);
      expect(mid.active).toBe(true);
      expect(mid.incoming).toBeCloseTo(0.5, 6);
      expect(mid.outgoing).toBeCloseTo(0.5, 6);

      const done = computeCrossfadeOpacities(0, 0.5, 0.5);
      expect(done).toEqual({ incoming: 1, outgoing: 0, active: false });
    });
  });

  describe("video in/out points and loop vs freeze", () => {
    const baseMedia = { id: 1, name: "clip.mp4", type: "video", ext: "mp4", duration: 10, width: 1920, height: 1080, has_thumb: true };

    it("resolves bounds from in_point, out_point, and duration", () => {
      expect(resolveVideoBounds({ in_point: 2, out_point: 6, media: baseMedia })).toEqual({ start: 2, end: 6 });
      expect(resolveVideoBounds({ in_point: null, out_point: null, media: baseMedia })).toEqual({ start: 0, end: 10 });
      expect(resolveVideoBounds({ in_point: 1, out_point: 20, media: baseMedia })).toEqual({ start: 1, end: 10 });
    });

    it("seeks to in_point if playback is before start", () => {
      const d = evaluateVideoPlayback({ in_point: 3, out_point: 8, loop: true, media: baseMedia }, 0.5, false);
      expect(d).toEqual({ seekTo: 3, shouldPause: false, isFinished: false });
    });

    it("loops back to in_point at out_point when loop is true", () => {
      const d = evaluateVideoPlayback({ in_point: 2, out_point: 5, loop: true, media: baseMedia }, 5.0, false);
      expect(d).toEqual({ seekTo: 2, shouldPause: false, isFinished: false });
    });

    it("freezes at out_point when loop is false", () => {
      const d = evaluateVideoPlayback({ in_point: 2, out_point: 5, loop: false, media: baseMedia }, 5.0, false);
      expect(d).toEqual({ seekTo: 5, shouldPause: true, isFinished: true });
    });
  });

  describe("arbitrateAudio (PRD audio rule)", () => {
    function makePanel(overrides: Partial<AudioPanelInput> & { id: number; panel_index: number; x: number }): AudioPanelInput {
      return {
        id: overrides.id,
        panel_index: overrides.panel_index,
        geometry: { x: overrides.x, y: overrides.geometry?.y ?? 0 },
        isVideo: overrides.isVideo ?? true,
        unmuted: overrides.unmuted ?? false,
        loop: overrides.loop ?? true,
        startedAt: overrides.startedAt ?? 0,
        isFinished: overrides.isFinished ?? false,
      };
    }

    it("plays only the earliest-started video (left to right on ties) when none are explicitly unmuted", () => {
      const panels = [
        makePanel({ id: 10, panel_index: 1, x: 0.5 }),
        makePanel({ id: 20, panel_index: 0, x: 0 }),
      ];
      const res = arbitrateAudio(panels);
      expect(res.primaryPanelId).toBe(20);
      expect([...res.audiblePanelIds]).toEqual([20]);
    });

    it("keeps earliest video heard AND allows additional unmuted panels simultaneously", () => {
      const panels = [
        makePanel({ id: 1, panel_index: 0, x: 0, unmuted: false }),
        makePanel({ id: 2, panel_index: 1, x: 0.5, unmuted: true }),
      ];
      const res = arbitrateAudio(panels);
      expect(res.primaryPanelId).toBe(1);
      expect([...res.audiblePanelIds].sort()).toEqual([1, 2]);
    });

    it("hands off audio to the next playing video when the primary video freezes/ends", () => {
      const panels = [
        makePanel({ id: 1, panel_index: 0, x: 0, loop: false, isFinished: true }),
        makePanel({ id: 2, panel_index: 1, x: 0.33, loop: false, isFinished: false }),
        makePanel({ id: 3, panel_index: 2, x: 0.66, loop: true, isFinished: false }),
      ];
      const res = arbitrateAudio(panels);
      expect(res.primaryPanelId).toBe(2);
      expect([...res.audiblePanelIds]).toEqual([2]);
    });

    it("keeps a looping video in its primary place", () => {
      const panels = [
        makePanel({ id: 1, panel_index: 0, x: 0, loop: true, isFinished: true }),
        makePanel({ id: 2, panel_index: 1, x: 0.5, loop: false, isFinished: false }),
      ];
      const res = arbitrateAudio(panels);
      expect(res.primaryPanelId).toBe(1);
      expect([...res.audiblePanelIds]).toEqual([1]);
    });

    it("ignores non-video panels", () => {
      const panels = [
        makePanel({ id: 1, panel_index: 0, x: 0, isVideo: false }),
        makePanel({ id: 2, panel_index: 1, x: 0.5, isVideo: true }),
      ];
      const res = arbitrateAudio(panels);
      expect(res.primaryPanelId).toBe(2);
      expect([...res.audiblePanelIds]).toEqual([2]);
    });
  });
});
