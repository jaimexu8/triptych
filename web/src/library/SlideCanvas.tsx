import { useState, type CSSProperties, type DragEvent } from "react";
import { DRAG_TYPE, parseDraggedMediaId } from "./drag";
import { videoPlaybackUrl } from "./media";
import { computePanelCssRect } from "./projectGeometry";
import type { Project, ProjectPanel, ProjectSlide } from "./types";

interface Props {
  project: Project;
  slide: ProjectSlide;
  selectedPanelId: number | null;
  onSelectPanel: (panelId: number) => void;
  onUpdatePanel: (panelId: number, updates: Record<string, unknown>) => Promise<boolean>;
  onSwapPanel: (panelId: number) => Promise<void>;
  onAutoFillPanel: (panelId: number) => Promise<void>;
  onEditPanelRule: (panel: ProjectPanel) => void;
  onRemoveFromTray: (trayId: number) => Promise<boolean>;
  onPreviewMedia: (mediaId: number) => void;
}

export function SlideCanvas({
  project,
  slide,
  selectedPanelId,
  onSelectPanel,
  onUpdatePanel,
  onSwapPanel,
  onAutoFillPanel,
  onEditPanelRule,
  onRemoveFromTray,
  onPreviewMedia,
}: Props) {
  const [dropPanelId, setDropPanelId] = useState<number | null>(null);

  const handlePanelDragOver = (e: DragEvent, panelId: number) => {
    if (!e.dataTransfer.types.includes(DRAG_TYPE) && !e.dataTransfer.types.includes("text/plain")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    if (dropPanelId !== panelId) setDropPanelId(panelId);
  };

  const handlePanelDrop = (e: DragEvent, panelId: number) => {
    e.preventDefault();
    setDropPanelId(null);
    const mediaId = parseDraggedMediaId(e.dataTransfer);
    if (mediaId !== null) {
      void onUpdatePanel(panelId, { media_id: mediaId, manual_pick: true });
    }
  };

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
              const cssRect = computePanelCssRect(
                panel.geometry,
                project.width,
                project.height,
                project.margin,
                project.gap,
              );
              const fit = panel.fit ?? project.default_fit;
              const isSelected = selectedPanelId === panel.id;
              const isDropOver = dropPanelId === panel.id;
              const panelClasses = [
                "editor-panel",
                isSelected ? "selected" : "",
                isDropOver ? "drop-over" : "",
              ]
                .filter(Boolean)
                .join(" ");

              const panelLabel = panel.media
                ? `Panel ${String(panel.panel_index + 1)}: ${panel.media.name}`
                : panel.source_deleted
                  ? `Panel ${String(panel.panel_index + 1)}: source deleted`
                  : `Panel ${String(panel.panel_index + 1)}: empty`;

              return (
                <div
                  key={panel.id}
                  data-panel-index={panel.panel_index}
                  className={panelClasses}
                  style={cssRect}
                  onDragOver={(e) => {
                    handlePanelDragOver(e, panel.id);
                  }}
                  onDragLeave={() => {
                    if (dropPanelId === panel.id) setDropPanelId(null);
                  }}
                  onDrop={(e) => {
                    handlePanelDrop(e, panel.id);
                  }}
                >
                  <button
                    type="button"
                    className="editor-panel-btn"
                    aria-label={panelLabel}
                    aria-pressed={isSelected}
                    title={panel.media ? "Double-click to preview" : undefined}
                    onClick={() => {
                      onSelectPanel(panel.id);
                    }}
                    onDoubleClick={() => {
                      if (panel.media) onPreviewMedia(panel.media.id);
                    }}
                  >
                    {panel.media ? (
                      panel.media.type === "video" ? (
                        <video
                          className="editor-panel-media"
                          src={videoPlaybackUrl(panel.media.id, panel.media.ext)}
                          muted={!panel.unmuted}
                          loop={panel.loop}
                          style={{
                            objectFit: fit,
                            objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
                          }}
                        />
                      ) : (
                        <img
                          className="editor-panel-media"
                          src={`/api/media/${String(panel.media.id)}/file`}
                          alt={panel.media.name}
                          style={{
                            objectFit: fit,
                            objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
                          }}
                        />
                      )
                    ) : panel.source_deleted ? (
                      <span className="editor-panel-deleted">Source deleted</span>
                    ) : (
                      <span className="editor-panel-empty">Drag media here</span>
                    )}
                  </button>

                  {panel.media ? (
                    <>
                      <div className="editor-panel-actions">
                        <button
                          type="button"
                          aria-pressed={panel.locked}
                          aria-label={panel.locked ? `Unlock panel ${String(panel.panel_index + 1)}` : `Lock panel ${String(panel.panel_index + 1)}`}
                          title={panel.locked ? "Locked: preserved across auto-place and reshuffle" : "Lock panel"}
                          onClick={() => {
                            void onUpdatePanel(panel.id, { locked: !panel.locked });
                          }}
                        >
                          {panel.locked ? "Locked" : "Lock"}
                        </button>
                        <button
                          type="button"
                          className="btn-swap"
                          aria-label={`Swap panel ${String(panel.panel_index + 1)} media`}
                          title="Swap with next matching media"
                          onClick={() => {
                            void onSwapPanel(panel.id);
                          }}
                        >
                          Swap
                        </button>
                        <button
                          type="button"
                          aria-pressed={Boolean(panel.rule)}
                          aria-label={`Edit panel ${String(panel.panel_index + 1)} rule`}
                          title={panel.rule ? `Rule: ${panel.rule}` : "Set rule"}
                          onClick={() => {
                            onEditPanelRule(panel);
                          }}
                        >
                          Rule
                        </button>
                        <button
                          type="button"
                          className="danger"
                          aria-label={`Clear panel ${String(panel.panel_index + 1)}`}
                          title="Clear panel"
                          onClick={() => {
                            void onUpdatePanel(panel.id, { clear_media: true });
                          }}
                        >
                          ×
                        </button>
                      </div>
                      {panel.rule && <div className="editor-panel-rule-badge">{panel.rule}</div>}
                    </>
                  ) : (
                    <div className="editor-panel-actions">
                      <button
                        type="button"
                        aria-label={`Auto-fill panel ${String(panel.panel_index + 1)}`}
                        onClick={() => {
                          void onAutoFillPanel(panel.id);
                        }}
                      >
                        Auto-fill
                      </button>
                      <button
                        type="button"
                        aria-pressed={Boolean(panel.rule)}
                        aria-label={`Edit panel ${String(panel.panel_index + 1)} rule`}
                        onClick={() => {
                          onEditPanelRule(panel);
                        }}
                      >
                        Rule
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {slide.tray.length > 0 && (
        <div className="slide-tray">
          <span className="slide-tray-label">Tray (overflow):</span>
          <div className="slide-tray-items">
            {slide.tray.map((tr) => (
              <div
                key={tr.id}
                className="slide-tray-chip"
                draggable
                onDragStart={(e) => {
                  const key = `m:${String(tr.media_id)}`;
                  e.dataTransfer.setData(DRAG_TYPE, key);
                  e.dataTransfer.setData("text/plain", key);
                  e.dataTransfer.effectAllowed = "copy";
                }}
              >
                <span>{tr.name}</span>
                <button
                  type="button"
                  aria-label={`Remove ${tr.name} from tray`}
                  onClick={() => {
                    void onRemoveFromTray(tr.id);
                  }}
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
