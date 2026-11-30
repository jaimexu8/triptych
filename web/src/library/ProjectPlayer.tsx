import { useCallback, useEffect, useRef, useState } from "react";
import type { Project, ProjectPanel, ProjectSlide } from "./types";

interface Props {
  project: Project;
  initialSlideIndex?: number;
  onClose: () => void;
}

export function ProjectPlayer({ project, initialSlideIndex = 0, onClose }: Props) {
  const [slideIndex, setSlideIndex] = useState(initialSlideIndex);
  const [playing, setPlaying] = useState(true);
  const [elapsed, setElapsed] = useState(0);
  const [controlsVisible, setControlsVisible] = useState(true);
  const hideTimer = useRef<number | null>(null);
  const videoRefs = useRef<Map<number, HTMLVideoElement>>(new Map());

  const currentSlide: ProjectSlide | undefined = project.slides[slideIndex];
  const slideDuration = currentSlide?.effective_duration ?? project.default_image_duration;

  // Next / Previous slide navigation
  const nextSlide = useCallback(() => {
    setSlideIndex((curr) => (curr + 1 < project.slides.length ? curr + 1 : 0));
    setElapsed(0);
  }, [project.slides.length]);

  const prevSlide = useCallback(() => {
    setSlideIndex((curr) => (curr > 0 ? curr - 1 : project.slides.length - 1));
    setElapsed(0);
  }, [project.slides.length]);

  // Keyboard handler
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      } else if (e.key === " ") {
        e.preventDefault();
        setPlaying((p) => !p);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        nextSlide();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        prevSlide();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [nextSlide, prevSlide, onClose]);

  // Slideshow playback timer
  useEffect(() => {
    if (!playing || !currentSlide) return;
    const intervalMs = 100;
    const timer = window.setInterval(() => {
      setElapsed((prev) => {
        const next = prev + intervalMs / 1000;
        if (next >= slideDuration) {
          nextSlide();
          return 0;
        }
        return next;
      });
    }, intervalMs);

    return () => {
      window.clearInterval(timer);
    };
  }, [playing, currentSlide, slideDuration, nextSlide]);

  // Auto-hide controls overlay after 3 seconds of inactivity
  const showControls = () => {
    setControlsVisible(true);
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      setControlsVisible(false);
    }, 3000);
  };

  // Video sync and audio arbitration
  useEffect(() => {
    if (!currentSlide) return;
    // Audio rule: first unmuted or earliest video gets sound, others muted
    const videoPanels = currentSlide.panels.filter((pa) => pa.media?.type === "video");
    const primaryAudioId = videoPanels.find((p) => p.unmuted)?.id ?? videoPanels[0]?.id;

    videoPanels.forEach((pa) => {
      const vid = videoRefs.current.get(pa.id);
      if (vid) {
        vid.muted = pa.id !== primaryAudioId && !pa.unmuted;
        if (pa.in_point !== null && vid.currentTime < pa.in_point) {
          vid.currentTime = pa.in_point;
        }
        if (playing) {
          void vid.play().catch(() => undefined);
        } else {
          vid.pause();
        }
      }
    });
  }, [slideIndex, playing, currentSlide]);

  if (!currentSlide) return null;

  return (
    <div
      className="project-player"
      onMouseMove={showControls}
      onClick={() => {
        showControls();
      }}
      style={{
        position: "fixed",
        inset: 0,
        background: project.bg_color || "#000",
        zIndex: 9999,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        overflow: "hidden",
        cursor: controlsVisible ? "default" : "none",
      }}
    >
      {/* Slide Canvas */}
      <div
        className="player-canvas"
        style={{
          width: "100%",
          height: "100%",
          position: "relative",
          padding: `${String(project.margin)}px`,
          boxSizing: "border-box",
        }}
      >
        <div style={{ position: "relative", width: "100%", height: "100%" }}>
          {currentSlide.panels.map((panel: ProjectPanel) => {
            const { x, y, w, h } = panel.geometry;
            const fit = panel.fit ?? project.default_fit;
            const focalX = `${String(panel.focal_x * 100)}%`;
            const focalY = `${String(panel.focal_y * 100)}%`;

            // Gap adjustment
            const halfGap = project.gap / 2;
            const leftStyle = `calc(${String(x * 100)}% + ${String(x > 0 ? halfGap : 0)}px)`;
            const topStyle = `calc(${String(y * 100)}% + ${String(y > 0 ? halfGap : 0)}px)`;
            const widthStyle = `calc(${String(w * 100)}% - ${String(project.gap * (1 - w))}px)`;
            const heightStyle = `calc(${String(h * 100)}% - ${String(project.gap * (1 - h))}px)`;

            return (
              <div
                key={panel.id}
                style={{
                  position: "absolute",
                  left: leftStyle,
                  top: topStyle,
                  width: widthStyle,
                  height: heightStyle,
                  overflow: "hidden",
                  background: "rgba(255,255,255,0.03)",
                }}
              >
                {panel.media ? (
                  panel.media.type === "video" ? (
                    <video
                      ref={(el) => {
                        if (el) videoRefs.current.set(panel.id, el);
                        else videoRefs.current.delete(panel.id);
                      }}
                      src={`/api/media/${String(panel.media.id)}/stream`}
                      loop={panel.loop}
                      playsInline
                      autoPlay={playing}
                      style={{
                        width: "100%",
                        height: "100%",
                        objectFit: fit,
                        objectPosition: `${focalX} ${focalY}`,
                      }}
                    />
                  ) : (
                    <img
                      src={`/api/media/${String(panel.media.id)}/file`}
                      alt={panel.media.name}
                      style={{
                        width: "100%",
                        height: "100%",
                        objectFit: fit,
                        objectPosition: `${focalX} ${focalY}`,
                      }}
                    />
                  )
                ) : panel.source_deleted ? (
                  <div
                    style={{
                      height: "100%",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      color: "#f66",
                      fontSize: 13,
                    }}
                  >
                    Source deleted
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      {/* Floating Controls Overlay */}
      {controlsVisible && (
        <div
          className="player-controls"
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            right: 0,
            background: "linear-gradient(transparent, rgba(0,0,0,0.85))",
            padding: "24px 32px 16px",
            display: "flex",
            flexDirection: "column",
            gap: 12,
            transition: "opacity 0.2s ease",
          }}
        >
          {/* Progress Bar */}
          <div
            style={{
              width: "100%",
              height: 4,
              background: "rgba(255,255,255,0.2)",
              borderRadius: 2,
              overflow: "hidden",
            }}
          >
            <div
              style={{
                width: `${String(Math.min(100, (elapsed / slideDuration) * 100))}%`,
                height: "100%",
                background: "var(--color-accent, #4f8cf6)",
                transition: "width 0.1s linear",
              }}
            />
          </div>

          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", color: "#fff" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  prevSlide();
                }}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "#fff",
                  fontSize: 18,
                  cursor: "pointer",
                }}
                title="Previous slide (Left Arrow)"
              >
                ◀
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setPlaying((p) => !p);
                }}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "#fff",
                  fontSize: 20,
                  cursor: "pointer",
                }}
                title={playing ? "Pause (Space)" : "Play (Space)"}
              >
                {playing ? "⏸" : "▶"}
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  nextSlide();
                }}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "#fff",
                  fontSize: 18,
                  cursor: "pointer",
                }}
                title="Next slide (Right Arrow)"
              >
                ▶
              </button>

              <span style={{ fontSize: 13, color: "#ccc", marginLeft: 8 }}>
                Slide {slideIndex + 1} of {project.slides.length} · {elapsed.toFixed(1)}s / {slideDuration.toFixed(1)}s
              </span>
            </div>

            <button
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
              style={{
                background: "rgba(255,255,255,0.15)",
                border: "none",
                color: "#fff",
                padding: "6px 14px",
                borderRadius: 4,
                cursor: "pointer",
                fontSize: 13,
              }}
              title="Exit fullscreen (Esc)"
            >
              Exit (Esc)
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
