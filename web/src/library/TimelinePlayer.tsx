import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { markActive } from "../activity";
import { videoPlaybackUrl } from "./media";
import { computePanelCssRect } from "./projectGeometry";
import { clipFrameAt, sceneAt } from "./timelineModel";
import { formatTimecode } from "./timecode";
import type { Project } from "./types";

interface Props {
  project: Project;
  startAt: number;
  onClose: () => void;
}

const DRIFT_SECONDS = 0.3;

function ClipVideo({
  mediaId,
  ext,
  expected,
  playing,
  muted,
  style,
}: {
  mediaId: number;
  ext: string;
  expected: number;
  playing: boolean;
  muted: boolean;
  style: CSSProperties;
}) {
  const ref = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const vid = ref.current;
    if (!vid || vid.readyState < 1) return;
    if (Math.abs(vid.currentTime - expected) > DRIFT_SECONDS || !playing) vid.currentTime = expected;
  }, [expected, playing]);

  useEffect(() => {
    const vid = ref.current;
    if (!vid) return;
    if (playing) void vid.play().catch(() => undefined);
    else vid.pause();
  }, [playing]);

  return (
    <video
      ref={ref}
      className="player-panel-media"
      src={videoPlaybackUrl(mediaId, ext)}
      muted={muted}
      playsInline
      preload="auto"
      style={style}
      onLoadedMetadata={(e) => {
        e.currentTarget.currentTime = expected;
        if (playing) void e.currentTarget.play().catch(() => undefined);
      }}
    />
  );
}

export function TimelinePlayer({ project, startAt, onClose }: Props) {
  const total = project.total_duration;
  const [t, setT] = useState(() => (startAt >= total - 0.05 ? 0 : startAt));
  const clock = useRef(t);
  const [playing, setPlaying] = useState(true);
  const [controlsVisible, setControlsVisible] = useState(true);
  const hideTimer = useRef<number | null>(null);

  const seek = useCallback(
    (next: number) => {
      clock.current = Math.max(0, Math.min(total, next));
      setT(clock.current);
    },
    [total],
  );

  const scheduleHide = useCallback(() => {
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      setControlsVisible(false);
    }, 3000);
  }, []);

  const showControls = useCallback(() => {
    setControlsVisible(true);
    scheduleHide();
  }, [scheduleHide]);

  useEffect(() => {
    scheduleHide();
    return () => {
      if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    };
  }, [scheduleHide]);

  useEffect(() => {
    if (!playing) return;
    markActive();
    let last = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const delta = Math.min(0.25, Math.max(0, (now - last) / 1000));
      last = now;
      const next = clock.current + delta;
      if (next >= total) {
        seek(total);
        setPlaying(false);
        return;
      }
      seek(next);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    const activity = window.setInterval(markActive, 5000);
    return () => {
      cancelAnimationFrame(frame);
      window.clearInterval(activity);
    };
  }, [playing, total, seek]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      } else if (e.key === " ") {
        e.preventDefault();
        if (!playing && t >= total - 0.05) seek(0);
        setPlaying(!playing);
      } else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        seek(t + (e.key === "ArrowRight" ? 5 : -5));
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
    };
  }, [onClose, seek, t, total, playing]);

  const at = sceneAt(project, t);
  const finished = !playing && t >= total - 0.05;

  return (
    <div
      className={controlsVisible ? "project-player" : "project-player controls-hidden"}
      role="dialog"
      aria-modal="true"
      aria-label={`Playing ${project.name}`}
      onMouseMove={showControls}
      onClick={showControls}
    >
      <div className="player-canvas-wrap" style={{ "--canvas-w": project.width, "--canvas-h": project.height } as CSSProperties}>
        {at && (
          <div key={at.slide.id} className="player-slide-layer" style={{ background: project.bg_color || "var(--bg)" }}>
            <div className="player-canvas-inner">
              {at.slide.panels.map((panel) => {
                const frame = clipFrameAt(panel, at.local);
                const media = frame?.clip.media ?? null;
                const style: CSSProperties = {
                  objectFit: panel.fit ?? project.default_fit,
                  objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
                };
                return (
                  <div
                    key={panel.id}
                    className="player-panel"
                    style={computePanelCssRect(panel.geometry, project.width, project.height, project.margin, project.gap)}
                  >
                    {frame && media?.type === "video" ? (
                      <ClipVideo
                        key={frame.clip.id}
                        mediaId={media.id}
                        ext={media.ext}
                        expected={frame.sourceTime}
                        playing={playing && !frame.held}
                        muted={frame.clip.muted}
                        style={style}
                      />
                    ) : frame && media ? (
                      <img className="player-panel-media" src={`/api/media/${String(media.id)}/file`} alt={media.name} style={style} />
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {controlsVisible && (
        <div
          className="player-controls"
          onClick={(e) => {
            e.stopPropagation();
          }}
        >
          <input
            className="player-seek"
            type="range"
            min={0}
            max={Math.max(0.1, total)}
            step={0.05}
            value={t}
            aria-label="Position"
            onChange={(e) => {
              seek(Number(e.target.value));
            }}
          />
          <div className="player-controls-row">
            <div className="player-transport">
              <button type="button" aria-label="Back 5 seconds" title="Back 5 seconds (Left Arrow)" onClick={() => { seek(t - 5); }}>
                ‹ 5s
              </button>
              <button
                type="button"
                className="primary"
                aria-label={playing ? "Pause" : finished ? "Replay" : "Play"}
                title="Play or pause (Space)"
                onClick={() => {
                  if (finished) seek(0);
                  setPlaying(!playing);
                }}
              >
                {playing ? "Pause" : finished ? "Replay" : "Play"}
              </button>
              <button type="button" aria-label="Forward 5 seconds" title="Forward 5 seconds (Right Arrow)" onClick={() => { seek(t + 5); }}>
                5s ›
              </button>
              <span className="player-status">
                {formatTimecode(t, 1)} / {formatTimecode(total, 1)}
                {project.slides.length > 1 && at ? ` · Scene ${String(at.index + 1)} of ${String(project.slides.length)}` : ""}
              </span>
            </div>
            <button type="button" aria-label="Exit playback" title="Exit (Esc)" onClick={onClose}>
              Exit (Esc)
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
