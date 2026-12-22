import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { markActive } from "../activity";
import { Loading } from "./Loading";
import { videoPlaybackUrl } from "./media";
import { panelMediaStyle } from "./panelFraming";
import { computePanelCssRect } from "./projectGeometry";
import { playbackPlan, syncStep, type VideoState } from "./playbackSync";
import { formatTimecode } from "./timecode";
import type { Project } from "./types";

interface Props {
  project: Project;
  startAt: number;
  onClose: () => void;
}

const WAIT_INDICATOR_MS = 300;

function readState(el: HTMLVideoElement): VideoState {
  return { readyState: el.readyState, seeking: el.seeking, paused: el.paused, ended: el.ended, currentTime: el.currentTime };
}

interface PlayerVideoProps {
  clipId: number;
  src: string;
  muted: boolean;
  style: CSSProperties;
  onRegister: (clipId: number, el: HTMLVideoElement | null) => void;
}

function PlayerVideo({ clipId, src, muted, style, onRegister }: PlayerVideoProps) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    onRegister(clipId, ref.current);
    return () => {
      onRegister(clipId, null);
    };
  }, [clipId, onRegister]);
  return <video ref={ref} className="player-panel-media" src={src} muted={muted} playsInline preload="auto" style={style} />;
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

  const videoEls = useRef(new Map<number, HTMLVideoElement>());
  const registerVideo = useCallback((clipId: number, el: HTMLVideoElement | null) => {
    if (el) videoEls.current.set(clipId, el);
    else videoEls.current.delete(clipId);
  }, []);

  const playingRef = useRef(playing);
  useEffect(() => {
    playingRef.current = playing;
  }, [playing]);
  const [waiting, setWaiting] = useState(false);

  useEffect(() => {
    let last = performance.now();
    let waitingSince: number | null = null;
    let frame = 0;
    const tick = (now: number) => {
      const delta = Math.min(0.25, Math.max(0, (now - last) / 1000));
      last = now;
      const plan = playbackPlan(project, clock.current);
      const states = new Map<number, VideoState>();
      for (const target of plan?.videos ?? []) {
        const el = videoEls.current.get(target.clipId);
        if (el) states.set(target.clipId, readState(el));
      }
      const step = syncStep({ t: clock.current, delta, total, playing: playingRef.current, videos: plan?.videos ?? [], states });
      for (const [clipId, time] of step.seek) {
        const el = videoEls.current.get(clipId);
        if (el) el.currentTime = time;
      }
      for (const clipId of step.pause) videoEls.current.get(clipId)?.pause();
      for (const clipId of step.play) void videoEls.current.get(clipId)?.play().catch(() => undefined);
      if (step.t !== clock.current) seek(step.t);
      if (step.finished) setPlaying(false);

      waitingSince = step.waiting && playingRef.current ? (waitingSince ?? now) : null;
      setWaiting(waitingSince !== null && now - waitingSince > WAIT_INDICATOR_MS);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [project, total, seek]);

  useEffect(() => {
    if (!playing) return;
    markActive();
    const activity = window.setInterval(markActive, 5000);
    return () => {
      window.clearInterval(activity);
    };
  }, [playing]);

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

  const plan = playbackPlan(project, t);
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
        {plan?.layers.map(({ slide, current, panels }) => (
          <div
            key={slide.id}
            className="player-slide-layer"
            style={{ background: project.bg_color || "var(--bg)", visibility: current ? undefined : "hidden" }}
          >
            <div className="player-canvas-inner">
              {panels.map(({ panel, clips }) => {
                const style = panelMediaStyle(panel, project.default_fit);
                return (
                  <div
                    key={panel.id}
                    className="player-panel"
                    style={computePanelCssRect(panel.geometry, project.width, project.height, project.margin, project.gap)}
                  >
                    {clips.map(({ clip, visible }) => {
                      const media = clip.media;
                      if (!media) return null;
                      const shown: CSSProperties = visible ? style : { ...style, visibility: "hidden" };
                      return media.type === "video" ? (
                        <PlayerVideo
                          key={clip.id}
                          clipId={clip.id}
                          src={videoPlaybackUrl(media.id, media.ext)}
                          muted={!current || !visible || clip.muted}
                          style={shown}
                          onRegister={registerVideo}
                        />
                      ) : (
                        <img key={clip.id} className="player-panel-media" src={`/api/media/${String(media.id)}/file`} alt={visible ? media.name : ""} style={shown} />
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
        {waiting && <Loading label="Buffering" />}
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
                {project.slides.length > 1 && plan ? ` · Scene ${String(plan.sceneIndex + 1)} of ${String(project.slides.length)}` : ""}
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
