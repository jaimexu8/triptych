import { useState, type CSSProperties, type DragEvent } from "react";
import { DRAG_TYPE, parseDraggedMediaId } from "./drag";
import { FrameVideo } from "./FrameVideo";
import { computePanelCssRect } from "./projectGeometry";
import { clipFrameAt } from "./timelineModel";
import type { Project, ProjectSlide } from "./types";

export interface ScrubPreview {
  clipId: number;
  panelId: number;
  mediaId: number;
  ext: string;
  time: number;
}

interface Props {
  project: Project;
  slide: ProjectSlide;
  local: number;
  selectedPanelId: number | null;
  scrub: ScrubPreview | null;
  onSelectPanel: (panelId: number, clipId: number | null) => void;
  onDropMedia: (panelId: number, mediaId: number) => void;
}

export function SceneCanvas({ project, slide, local, selectedPanelId, scrub, onSelectPanel, onDropMedia }: Props) {
  const [dropPanelId, setDropPanelId] = useState<number | null>(null);

  return (
    <div className="editor-canvas-column">
      <div className="editor-canvas-area">
        <div
          className="editor-canvas"
          style={
            {
              "--canvas-w": project.width,
              "--canvas-h": project.height,
              background: project.bg_color || "var(--bg)",
            } as CSSProperties
          }
        >
          <div className="editor-canvas-inner">
            {slide.panels.map((panel) => {
              const frame = clipFrameAt(panel, local);
              const fit = panel.fit ?? project.default_fit;
              const mediaStyle: CSSProperties = {
                objectFit: fit,
                objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
              };
              const scrubbing = scrub?.panelId === panel.id ? scrub : null;
              const media = frame?.clip.media ?? null;
              const label = `Track ${String(panel.panel_index + 1)}`;
              let content;
              if (scrubbing) {
                content = (
                  <FrameVideo
                    className="editor-panel-media"
                    mediaId={scrubbing.mediaId}
                    ext={scrubbing.ext}
                    time={scrubbing.time}
                    style={mediaStyle}
                  />
                );
              } else if (frame && media?.type === "video") {
                content = (
                  <FrameVideo
                    className="editor-panel-media"
                    mediaId={media.id}
                    ext={media.ext}
                    time={frame.sourceTime}
                    style={mediaStyle}
                  />
                );
              } else if (frame && media) {
                content = (
                  <img className="editor-panel-media" src={`/api/media/${String(media.id)}/file`} alt={media.name} style={mediaStyle} />
                );
              } else if (frame) {
                content = <span className="editor-panel-deleted">Source deleted</span>;
              } else {
                content = <span className="editor-panel-empty">Drag videos or images here</span>;
              }
              const classes = ["editor-panel", selectedPanelId === panel.id ? "selected" : "", dropPanelId === panel.id ? "drop-over" : ""]
                .filter(Boolean)
                .join(" ");
              return (
                <div
                  key={panel.id}
                  data-panel-index={panel.panel_index}
                  className={classes}
                  style={computePanelCssRect(panel.geometry, project.width, project.height, project.margin, project.gap)}
                  onDragOver={(e: DragEvent) => {
                    if (!e.dataTransfer.types.includes(DRAG_TYPE) && !e.dataTransfer.types.includes("text/plain")) return;
                    e.preventDefault();
                    e.dataTransfer.dropEffect = "copy";
                    if (dropPanelId !== panel.id) setDropPanelId(panel.id);
                  }}
                  onDragLeave={() => {
                    if (dropPanelId === panel.id) setDropPanelId(null);
                  }}
                  onDrop={(e: DragEvent) => {
                    e.preventDefault();
                    setDropPanelId(null);
                    const mediaId = parseDraggedMediaId(e.dataTransfer);
                    if (mediaId !== null) onDropMedia(panel.id, mediaId);
                  }}
                >
                  <button
                    type="button"
                    className="editor-panel-btn"
                    aria-label={media ? `${label}: ${media.name}` : `${label}: empty`}
                    aria-pressed={selectedPanelId === panel.id}
                    onClick={() => {
                      onSelectPanel(panel.id, frame?.clip.id ?? null);
                    }}
                  >
                    {content}
                  </button>
                  {slide.panels.length > 1 && <span className="editor-track-badge">{label}</span>}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
