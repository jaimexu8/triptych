import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { markActive } from "../activity";
import {
  advancePlayback,
  arbitrateAudio,
  computeCrossfadeOpacities,
  createPlaybackState,
  evaluateVideoPlayback,
  jumpToSlide,
  markPanelFinished,
  resolveVideoBounds,
  type PlaybackState,
} from "./playerLogic";
import { videoPlaybackUrl } from "./media";
import { computePanelCssRect } from "./projectGeometry";
import type { Project, ProjectPanel, ProjectSlide } from "./types";

interface Props {
  project: Project;
  initialSlideIndex?: number;
  onClose: () => void;
}

const TICK_MS = 50;

export function ProjectPlayer({ project, initialSlideIndex = 0, onClose }: Props) {
  const slideCount = project.slides.length;
  const startIdx = slideCount > 0 ? Math.max(0, Math.min(initialSlideIndex, slideCount - 1)) : 0;

  const [playback, setPlayback] = useState<PlaybackState>(() => createPlaybackState(startIdx));
  const [playing, setPlaying] = useState(true);
  const [controlsVisible, setControlsVisible] = useState(true);

  const hideTimer = useRef<number | null>(null);
  const videoRefs = useRef<Map<string, HTMLVideoElement>>(new Map());

  const currentSlide: ProjectSlide | undefined = project.slides[playback.slideIndex];
  const outgoingSlide: ProjectSlide | undefined =
    playback.outgoingSlideIndex !== null ? project.slides[playback.outgoingSlideIndex] : undefined;
  const slideDuration = currentSlide?.effective_duration ?? project.default_image_duration;

  const finishedIds = useMemo(() => new Set(playback.finishedPanelIds), [playback.finishedPanelIds]);

  const audiblePanelIds = useMemo(() => {
    if (!currentSlide) return new Set<number>();
    return arbitrateAudio(
      currentSlide.panels.map((pa) => ({
        id: pa.id,
        panel_index: pa.panel_index,
        geometry: { x: pa.geometry.x, y: pa.geometry.y },
        isVideo: pa.media?.type === "video",
        unmuted: pa.unmuted,
        loop: pa.loop,
        isFinished: finishedIds.has(pa.id),
      })),
    ).audiblePanelIds;
  }, [currentSlide, finishedIds]);

  const crossfade = computeCrossfadeOpacities(
    playback.outgoingSlideIndex,
    playback.transitionElapsed,
    project.crossfade,
  );

  const goNext = useCallback(() => {
    setPlayback((prev) => jumpToSlide(prev, prev.slideIndex + 1, slideCount, project.crossfade));
  }, [slideCount, project.crossfade]);

  const goPrev = useCallback(() => {
    setPlayback((prev) => jumpToSlide(prev, prev.slideIndex - 1, slideCount, project.crossfade));
  }, [slideCount, project.crossfade]);

  const scheduleHideControls = useCallback(() => {
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      setControlsVisible(false);
    }, 3000);
  }, []);

  const showControls = useCallback(() => {
    setControlsVisible(true);
    scheduleHideControls();
  }, [scheduleHideControls]);

  useEffect(() => {
    scheduleHideControls();
    return () => {
      if (hideTimer.current !== null) {
        window.clearTimeout(hideTimer.current);
        hideTimer.current = null;
      }
    };
  }, [scheduleHideControls]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      } else if (e.key === " ") {
        e.preventDefault();
        setPlaying((p) => !p);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        goNext();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        goPrev();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
    };
  }, [goNext, goPrev, onClose]);

  useEffect(() => {
    if (!playing || !currentSlide) return;
    markActive();
    let lastTick = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const deltaSec = Math.min(0.25, Math.max(0, (now - lastTick) / 1000));
      lastTick = now;
      markActive();
      setPlayback((prev) => advancePlayback(prev, deltaSec, slideDuration, slideCount, project.crossfade));
    }, TICK_MS);

    return () => {
      window.clearInterval(timer);
    };
  }, [playing, currentSlide, slideDuration, slideCount, project.crossfade]);

  const syncVideoElement = useCallback(
    (panel: ProjectPanel, vid: HTMLVideoElement, entrySeq: number) => {
      const decision = evaluateVideoPlayback(panel, vid.currentTime, vid.ended, vid.duration);
      if (decision.seekTo !== null && Math.abs(vid.currentTime - decision.seekTo) > 0.03) {
        vid.currentTime = decision.seekTo;
      }
      if (decision.shouldPause) {
        vid.pause();
      } else if (decision.seekTo !== null && playing) {
        void vid.play().catch(() => undefined);
      }
      if (decision.isFinished) {
        setPlayback((prev) => markPanelFinished(prev, entrySeq, panel.id));
      }
    },
    [playing],
  );

  useEffect(() => {
    if (outgoingSlide && playback.outgoingEntrySeq !== null) {
      for (const pa of outgoingSlide.panels) {
        if (pa.media?.type !== "video") continue;
        const vid = videoRefs.current.get(`${String(playback.outgoingEntrySeq)}:${String(pa.id)}`);
        if (!vid) continue;
        vid.muted = true;
        vid.pause();
      }
    }

    if (!currentSlide) return;

    for (const pa of currentSlide.panels) {
      if (pa.media?.type !== "video") continue;
      const vid = videoRefs.current.get(`${String(playback.entrySeq)}:${String(pa.id)}`);
      if (!vid) continue;

      vid.muted = !audiblePanelIds.has(pa.id);
      const { start } = resolveVideoBounds(pa, vid.duration);
      if (vid.readyState >= 1 && vid.currentTime < start - 0.02) {
        vid.currentTime = start;
      }

      if (playing && !finishedIds.has(pa.id)) {
        void vid.play().catch(() => undefined);
      } else {
        vid.pause();
      }
    }
  }, [
    currentSlide,
    outgoingSlide,
    playback.entrySeq,
    playback.outgoingEntrySeq,
    playing,
    finishedIds,
    audiblePanelIds,
  ]);

  const registerVideo = useCallback((entrySeq: number, panelId: number, el: HTMLVideoElement | null) => {
    const key = `${String(entrySeq)}:${String(panelId)}`;
    if (el) videoRefs.current.set(key, el);
    else videoRefs.current.delete(key);
  }, []);

  if (!currentSlide) return null;

  const layers: { slide: ProjectSlide; entrySeq: number; interactive: boolean; opacity: number }[] = [];
  if (crossfade.active && outgoingSlide && playback.outgoingEntrySeq !== null) {
    layers.push({
      slide: outgoingSlide,
      entrySeq: playback.outgoingEntrySeq,
      interactive: false,
      opacity: crossfade.outgoing,
    });
  }
  layers.push({
    slide: currentSlide,
    entrySeq: playback.entrySeq,
    interactive: true,
    opacity: crossfade.incoming,
  });

  const renderSlideLayer = (
    slide: ProjectSlide,
    entrySeq: number,
    interactive: boolean,
    opacity: number,
  ) => (
    <div
      key={`entry-${String(entrySeq)}`}
      className="player-slide-layer"
      style={{
        background: project.bg_color || "var(--bg)",
        opacity,
      }}
    >
      <div className="player-canvas-inner">
        {slide.panels.map((panel: ProjectPanel) => {
          const cssRect = computePanelCssRect(
            panel.geometry,
            project.width,
            project.height,
            project.margin,
            project.gap,
          );
          const fit = panel.fit ?? project.default_fit;
          const objectPosition = `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`;

          return (
            <div key={panel.id} className="player-panel" style={cssRect}>
              {panel.media ? (
                panel.media.type === "video" ? (
                  <video
                    ref={(el) => {
                      registerVideo(entrySeq, panel.id, el);
                    }}
                    className="player-panel-media"
                    src={videoPlaybackUrl(panel.media.id, panel.media.ext)}
                    muted={!interactive || !audiblePanelIds.has(panel.id)}
                    playsInline
                    autoPlay={interactive && playing}
                    style={{ objectFit: fit, objectPosition }}
                    onLoadedMetadata={
                      interactive
                        ? (e) => {
                            const vid = e.currentTarget;
                            const { start } = resolveVideoBounds(panel, vid.duration);
                            if (start > 0 && vid.currentTime < start) {
                              vid.currentTime = start;
                            }
                          }
                        : undefined
                    }
                    onTimeUpdate={
                      interactive
                        ? (e) => {
                            syncVideoElement(panel, e.currentTarget, entrySeq);
                          }
                        : undefined
                    }
                    onEnded={
                      interactive
                        ? (e) => {
                            syncVideoElement(panel, e.currentTarget, entrySeq);
                          }
                        : undefined
                    }
                  />
                ) : (
                  <img
                    className="player-panel-media"
                    src={`/api/media/${String(panel.media.id)}/file`}
                    alt={panel.media.name}
                    style={{ objectFit: fit, objectPosition }}
                  />
                )
              ) : panel.source_deleted ? (
                <div className="player-panel-deleted">Source deleted</div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );

  const progressPct = Math.min(100, (playback.elapsed / Math.max(0.1, slideDuration)) * 100);

  return (
    <div
      className={controlsVisible ? "project-player" : "project-player controls-hidden"}
      role="dialog"
      aria-modal="true"
      aria-label={`Playing ${project.name}`}
      onMouseMove={showControls}
      onClick={showControls}
    >
      <div
        className="player-canvas-wrap"
        style={
          {
            "--canvas-w": project.width,
            "--canvas-h": project.height,
          } as CSSProperties
        }
      >
        {layers.map((layer) => renderSlideLayer(layer.slide, layer.entrySeq, layer.interactive, layer.opacity))}
      </div>

      {controlsVisible && (
        <div
          className="player-controls"
          onClick={(e) => {
            e.stopPropagation();
          }}
        >
          <div className="player-progress">
            <div className="player-progress-bar" style={{ width: `${String(progressPct)}%` }} />
          </div>

          <div className="player-controls-row">
            <div className="player-transport">
              <button
                type="button"
                aria-label="Previous slide"
                title="Previous slide (Left Arrow)"
                onClick={goPrev}
              >
                ‹
              </button>
              <button
                type="button"
                className="primary"
                aria-label={playing ? "Pause" : "Play"}
                title={playing ? "Pause (Space)" : "Play (Space)"}
                onClick={() => {
                  setPlaying((p) => !p);
                }}
              >
                {playing ? "Pause" : "Play"}
              </button>
              <button
                type="button"
                aria-label="Next slide"
                title="Next slide (Right Arrow)"
                onClick={goNext}
              >
                ›
              </button>

              <span className="player-status">
                Slide {playback.slideIndex + 1} of {slideCount} · {playback.elapsed.toFixed(1)}s /{" "}
                {slideDuration.toFixed(1)}s
              </span>
            </div>

            <button
              type="button"
              aria-label="Exit playback"
              title="Exit fullscreen (Esc)"
              onClick={onClose}
            >
              Exit (Esc)
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
