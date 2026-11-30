import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { ProjectPlayer } from "./ProjectPlayer";
import type { Nav } from "./Chrome";
import type { Project, ProjectPanel, ProjectSlide } from "./types";

interface Props {
  projectId: number;
  onNavigate: (nav: Nav) => void;
  onToast: (message: string, undoBatchId?: string) => void;
}

const PRESETS = [
  { id: "row-2", label: "2-up" },
  { id: "row-3", label: "3-up" },
  { id: "row-4", label: "4-up" },
  { id: "grid-2x2", label: "2×2 Grid" },
  { id: "large-left-2-stacked", label: "1 Large + 2 Stacked" },
  { id: "col-3", label: "3 Vertical" },
];

export function ProjectEditor({ projectId, onNavigate, onToast }: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [loading, setLoading] = useState(true);
  const [activeSlideIndex, setActiveSlideIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [selectedPanelId, setSelectedPanelId] = useState<number | null>(null);

  // Form states for project settings
  const [name, setName] = useState("");
  const [bgColor, setBgColor] = useState("#000000");
  const [gap, setGap] = useState(8);
  const [margin, setMargin] = useState(16);
  const [defaultFit, setDefaultFit] = useState<"cover" | "contain">("cover");
  const [defaultDur, setDefaultDur] = useState(5.0);
  const [crossfade, setCrossfade] = useState(0.0);

  const load = () => {
    getJson<Project>(`/api/projects/${String(projectId)}`)
      .then((p) => {
        setProject(p);
        setName(p.name);
        setBgColor(p.bg_color);
        setGap(p.gap);
        setMargin(p.margin);
        setDefaultFit(p.default_fit);
        setDefaultDur(p.default_image_duration);
        setCrossfade(p.crossfade);
        setLoading(false);
      })
      .catch(() => {
        onToast("Failed to load project");
        setLoading(false);
      });
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const currentSlide: ProjectSlide | undefined = project?.slides[activeSlideIndex] ?? project?.slides[0];

  const saveSettings = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!project) return;
    try {
      const updated = await send<Project>("PATCH", `/api/projects/${String(projectId)}`, {
        name,
        bg_color: bgColor,
        gap,
        margin,
        default_fit: defaultFit,
        default_image_duration: defaultDur,
        crossfade,
      });
      setProject(updated);
      setSettingsOpen(false);
      onToast("Saved project settings");
    } catch {
      onToast("Failed to save settings");
    }
  };

  const addSlide = async () => {
    try {
      const updated = await send<Project>("POST", `/api/projects/${String(projectId)}/slides`, {
        layout_preset: currentSlide?.layout_preset ?? "row-3",
      });
      setProject(updated);
      setActiveSlideIndex(updated.slides.length - 1);
      onToast("Added slide");
    } catch {
      onToast("Failed to add slide");
    }
  };

  const duplicateSlide = async (slideId: number) => {
    try {
      const updated = await send<Project>("POST", `/api/projects/${String(projectId)}/slides/${String(slideId)}/duplicate`, {});
      setProject(updated);
      setActiveSlideIndex((i) => i + 1);
      onToast("Duplicated slide");
    } catch {
      onToast("Failed to duplicate slide");
    }
  };

  const deleteSlide = async (slideId: number) => {
    if (!project || project.slides.length <= 1) {
      onToast("Projects must have at least one slide");
      return;
    }
    try {
      const updated = await send<Project>("DELETE", `/api/projects/${String(projectId)}/slides/${String(slideId)}`);
      setProject(updated);
      setActiveSlideIndex((i) => Math.max(0, i - 1));
      onToast("Deleted slide");
    } catch {
      onToast("Failed to delete slide");
    }
  };

  const changeLayout = async (preset: string) => {
    if (!currentSlide) return;
    try {
      const updated = await send<Project>("PATCH", `/api/projects/${String(projectId)}/slides/${String(currentSlide.id)}`, {
        layout_preset: preset,
      });
      setProject(updated);
    } catch {
      onToast("Failed to change layout");
    }
  };

  const updateSlideDurationOverride = async (dur: number | null) => {
    if (!currentSlide) return;
    try {
      const updated = await send<Project>("PATCH", `/api/projects/${String(projectId)}/slides/${String(currentSlide.id)}`, {
        duration_override: dur,
      });
      setProject(updated);
    } catch {
      onToast("Failed to update duration");
    }
  };

  const updatePanel = async (panelId: number, updates: Record<string, unknown>) => {
    try {
      const updated = await send<Project>("PATCH", `/api/projects/${String(projectId)}/panels/${String(panelId)}`, updates);
      setProject(updated);
    } catch {
      onToast("Failed to update panel");
    }
  };

  const handlePanelDrop = (e: React.DragEvent, panelId: number) => {
    e.preventDefault();
    const mediaKey = e.dataTransfer.getData("application/x-triptych-item") || e.dataTransfer.getData("text/plain");
    const mMatch = /^m:(\d+)$/.exec(mediaKey);
    if (mMatch) {
      const mediaId = Number(mMatch[1]);
      void updatePanel(panelId, { media_id: mediaId });
    }
  };

  const removeFromTray = async (trayId: number) => {
    try {
      const updated = await send<Project>("DELETE", `/api/projects/${String(projectId)}/tray/${String(trayId)}`);
      setProject(updated);
    } catch {
      onToast("Failed to remove item from tray");
    }
  };

  if (loading || !project) {
    return <div style={{ padding: 40, textAlign: "center", color: "var(--color-text-muted)" }}>Loading project…</div>;
  }

  return (
    <div className="project-editor" style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      {/* Editor Header */}
      <header
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "10px 20px",
          borderBottom: "1px solid var(--color-border, #333)",
          background: "var(--color-bg-surface, #1e1e24)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <button
            onClick={() => {
              onNavigate({ view: "projects", folderId: null, flat: false });
            }}
            style={{
              background: "transparent",
              border: "none",
              color: "inherit",
              cursor: "pointer",
              fontSize: 14,
            }}
          >
            ← Projects
          </button>
          <span style={{ color: "var(--color-border, #444)" }}>|</span>
          <span style={{ fontWeight: 600, fontSize: 16 }}>{project.name}</span>
          <span style={{ fontSize: 12, color: "var(--color-text-muted)", background: "rgba(255,255,255,0.06)", padding: "2px 8px", borderRadius: 4 }}>
            {project.width} × {project.height}
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          {/* Preset Layout Picker */}
          <div style={{ display: "flex", gap: 4, background: "rgba(0,0,0,0.3)", padding: 3, borderRadius: 6 }}>
            {PRESETS.map((pr) => (
              <button
                key={pr.id}
                onClick={() => void changeLayout(pr.id)}
                style={{
                  padding: "4px 8px",
                  fontSize: 12,
                  background: currentSlide?.layout_preset === pr.id ? "var(--color-accent, #4f8cf6)" : "transparent",
                  color: currentSlide?.layout_preset === pr.id ? "#fff" : "inherit",
                  border: "none",
                  borderRadius: 4,
                  cursor: "pointer",
                }}
              >
                {pr.label}
              </button>
            ))}
          </div>

          <button
            onClick={() => {
              setSettingsOpen(true);
            }}
            style={{
              padding: "6px 12px",
              background: "transparent",
              border: "1px solid var(--color-border, #444)",
              color: "inherit",
              borderRadius: 4,
              cursor: "pointer",
              fontSize: 13,
            }}
          >
            Settings
          </button>

          <button
            className="btn-play"
            onClick={() => {
              setPlaying(true);
            }}
            style={{
              padding: "6px 16px",
              background: "var(--color-accent, #4f8cf6)",
              color: "#fff",
              border: "none",
              borderRadius: 4,
              cursor: "pointer",
              fontSize: 13,
              fontWeight: 500,
            }}
          >
            ▶ Play
          </button>
        </div>
      </header>

      {/* Main Slide Workspace */}
      <div
        style={{
          flex: 1,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          padding: 24,
          background: "var(--color-bg, #121216)",
          overflow: "auto",
        }}
      >
        {currentSlide && (
          <div
            style={{
              aspectRatio: `${String(project.width)} / ${String(project.height)}`,
              width: "100%",
              maxWidth: 960,
              maxHeight: "100%",
              background: project.bg_color || "#000",
              boxShadow: "0 8px 32px rgba(0,0,0,0.5)",
              borderRadius: 6,
              position: "relative",
              padding: `${String(project.margin)}px`,
              boxSizing: "border-box",
            }}
          >
            <div style={{ position: "relative", width: "100%", height: "100%" }}>
              {currentSlide.panels.map((panel: ProjectPanel) => {
                const { x, y, w, h } = panel.geometry;
                const fit = panel.fit ?? project.default_fit;
                const isSelected = selectedPanelId === panel.id;

                const halfGap = project.gap / 2;
                const leftStyle = `calc(${String(x * 100)}% + ${String(x > 0 ? halfGap : 0)}px)`;
                const topStyle = `calc(${String(y * 100)}% + ${String(y > 0 ? halfGap : 0)}px)`;
                const widthStyle = `calc(${String(w * 100)}% - ${String(project.gap * (1 - w))}px)`;
                const heightStyle = `calc(${String(h * 100)}% - ${String(project.gap * (1 - h))}px)`;

                return (
                  <div
                    key={panel.id}
                    onClick={() => {
                      setSelectedPanelId(panel.id);
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      e.dataTransfer.dropEffect = "copy";
                    }}
                    onDrop={(e) => {
                      handlePanelDrop(e, panel.id);
                    }}
                    style={{
                      position: "absolute",
                      left: leftStyle,
                      top: topStyle,
                      width: widthStyle,
                      height: heightStyle,
                      overflow: "hidden",
                      border: isSelected ? "2px solid var(--color-accent, #4f8cf6)" : "1px dashed rgba(255,255,255,0.2)",
                      boxSizing: "border-box",
                      background: "rgba(255,255,255,0.02)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      cursor: "pointer",
                    }}
                  >
                    {panel.media ? (
                      <div style={{ width: "100%", height: "100%", position: "relative" }}>
                        {panel.media.type === "video" ? (
                          <video
                            src={`/api/media/${String(panel.media.id)}/stream`}
                            muted={!panel.unmuted}
                            loop={panel.loop}
                            style={{
                              width: "100%",
                              height: "100%",
                              objectFit: fit,
                              objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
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
                              objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
                            }}
                          />
                        )}

                        {/* Panel Actions Overlay on hover / selected */}
                        <div
                          style={{
                            position: "absolute",
                            top: 6,
                            right: 6,
                            display: "flex",
                            gap: 4,
                            background: "rgba(0,0,0,0.65)",
                            padding: "3px 6px",
                            borderRadius: 4,
                          }}
                        >
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              void updatePanel(panel.id, { fit: fit === "cover" ? "contain" : "cover" });
                            }}
                            title={`Fit: ${fit} (click to toggle)`}
                            style={{ background: "transparent", border: "none", color: "#fff", cursor: "pointer", fontSize: 11 }}
                          >
                            {fit === "cover" ? "Cover" : "Contain"}
                          </button>
                          {panel.media.type === "video" && (
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                void updatePanel(panel.id, { unmuted: !panel.unmuted });
                              }}
                              title={panel.unmuted ? "Mute" : "Unmute"}
                              style={{ background: "transparent", border: "none", color: "#fff", cursor: "pointer", fontSize: 11 }}
                            >
                              {panel.unmuted ? "🔊" : "🔇"}
                            </button>
                          )}
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              void updatePanel(panel.id, { clear_media: true });
                            }}
                            title="Clear panel"
                            style={{ background: "transparent", border: "none", color: "#f88", cursor: "pointer", fontSize: 12 }}
                          >
                            ×
                          </button>
                        </div>
                      </div>
                    ) : panel.source_deleted ? (
                      <div style={{ textAlign: "center", color: "#f66", padding: 8 }}>
                        <div style={{ fontSize: 18, marginBottom: 4 }}>⚠️</div>
                        <div style={{ fontSize: 12, fontWeight: 500 }}>Source deleted</div>
                      </div>
                    ) : (
                      <div style={{ textAlign: "center", color: "var(--color-text-muted)", padding: 8 }}>
                        <div style={{ fontSize: 20, marginBottom: 4 }}>+</div>
                        <div style={{ fontSize: 11 }}>Drag media here</div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Slide Tray (if any items overflowed after layout change) */}
      {currentSlide && currentSlide.tray.length > 0 && (
        <div
          style={{
            padding: "8px 20px",
            background: "var(--color-bg-subtle, #18181f)",
            borderTop: "1px solid var(--color-border, #333)",
            display: "flex",
            alignItems: "center",
            gap: 12,
          }}
        >
          <span style={{ fontSize: 12, color: "var(--color-text-muted)", fontWeight: 500 }}>Tray (overflow):</span>
          <div style={{ display: "flex", gap: 8, overflowX: "auto" }}>
            {currentSlide.tray.map((tr) => (
              <div
                key={tr.id}
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData("application/x-triptych-item", `m:${String(tr.media_id)}`);
                }}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "4px 8px",
                  background: "var(--color-bg-surface, #24242c)",
                  borderRadius: 4,
                  fontSize: 12,
                  border: "1px solid var(--color-border, #444)",
                  cursor: "grab",
                }}
              >
                <span>{tr.name}</span>
                <button
                  onClick={() => void removeFromTray(tr.id)}
                  style={{ background: "transparent", border: "none", color: "#888", cursor: "pointer" }}
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Bottom Slide Strip */}
      <footer
        style={{
          display: "flex",
          alignItems: "center",
          gap: 12,
          padding: "12px 20px",
          borderTop: "1px solid var(--color-border, #333)",
          background: "var(--color-bg-surface, #1e1e24)",
          overflowX: "auto",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, flex: 1 }}>
          {project.slides.map((s, idx) => {
            const isActive = idx === activeSlideIndex;
            return (
              <div
                key={s.id}
                onClick={() => {
                  setActiveSlideIndex(idx);
                }}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  cursor: "pointer",
                }}
              >
                <div
                  style={{
                    width: 72,
                    height: 44,
                    background: "#000",
                    borderRadius: 4,
                    border: isActive ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    position: "relative",
                    overflow: "hidden",
                  }}
                >
                  <span style={{ fontSize: 11, color: "#ccc" }}>#{idx + 1}</span>
                </div>
                <span style={{ fontSize: 10, color: "var(--color-text-muted)", marginTop: 2 }}>
                  {s.effective_duration.toFixed(0)}s
                </span>
              </div>
            );
          })}

          <button
            aria-label="Add slide"
            onClick={() => void addSlide()}
            style={{
              width: 44,
              height: 44,
              background: "transparent",
              border: "1px dashed var(--color-border, #444)",
              borderRadius: 4,
              color: "inherit",
              cursor: "pointer",
              fontSize: 18,
            }}
            title="Add slide"
          >
            +
          </button>
        </div>

        {/* Current Slide Controls */}
        {currentSlide && (
          <div style={{ display: "flex", alignItems: "center", gap: 10, borderLeft: "1px solid var(--color-border, #333)", paddingLeft: 14 }}>
            <label style={{ fontSize: 12, color: "var(--color-text-muted)" }}>Duration:</label>
            <input
              type="number"
              min={1}
              max={120}
              step={0.5}
              placeholder="Auto"
              value={currentSlide.duration_override ?? ""}
              onChange={(e) => {
                const val = e.target.value ? Number(e.target.value) : null;
                void updateSlideDurationOverride(val);
              }}
              style={{
                width: 60,
                padding: "4px 6px",
                background: "var(--color-bg)",
                border: "1px solid var(--color-border, #444)",
                color: "inherit",
                borderRadius: 4,
                fontSize: 12,
              }}
              title="Slide duration override in seconds"
            />
            <button
              onClick={() => void duplicateSlide(currentSlide.id)}
              style={{ padding: "4px 8px", fontSize: 12, background: "transparent", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4, cursor: "pointer" }}
            >
              Duplicate
            </button>
            <button
              onClick={() => void deleteSlide(currentSlide.id)}
              disabled={project.slides.length <= 1}
              style={{ padding: "4px 8px", fontSize: 12, background: "transparent", border: "1px solid #722", color: "#f66", borderRadius: 4, cursor: "pointer" }}
            >
              Delete
            </button>
          </div>
        )}
      </footer>

      {/* Project Settings Modal */}
      {settingsOpen && (
        <div
          className="modal-backdrop"
          onClick={() => {
            setSettingsOpen(false);
          }}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.6)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
        >
          <div
            className="modal"
            onClick={(e) => {
              e.stopPropagation();
            }}
            style={{
              background: "var(--color-bg-surface, #24242c)",
              padding: 24,
              borderRadius: 8,
              width: 480,
              maxWidth: "90vw",
              border: "1px solid var(--color-border, #444)",
            }}
          >
            <h3 style={{ margin: "0 0 16px 0" }}>Project Settings</h3>
            <form onSubmit={(e) => void saveSettings(e)}>
              <div style={{ marginBottom: 12 }}>
                <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                  style={{ width: "100%", padding: "6px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                />
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 12 }}>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Background Color</label>
                  <input
                    type="color"
                    value={bgColor}
                    onChange={(e) => {
                      setBgColor(e.target.value);
                    }}
                    style={{ width: "100%", height: 36, padding: 0, border: "none", borderRadius: 4, cursor: "pointer" }}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Default Panel Fit</label>
                  <select
                    value={defaultFit}
                    onChange={(e) => {
                      setDefaultFit(e.target.value as "cover" | "contain");
                    }}
                    style={{ width: "100%", padding: "8px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                  >
                    <option value="cover">Cover (crop to fill)</option>
                    <option value="contain">Contain (letterbox)</option>
                  </select>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 12 }}>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Panel Gap (px)</label>
                  <input
                    type="number"
                    min={0}
                    max={64}
                    value={gap}
                    onChange={(e) => {
                      setGap(Number(e.target.value));
                    }}
                    style={{ width: "100%", padding: "6px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Outer Margin (px)</label>
                  <input
                    type="number"
                    min={0}
                    max={128}
                    value={margin}
                    onChange={(e) => {
                      setMargin(Number(e.target.value));
                    }}
                    style={{ width: "100%", padding: "6px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                  />
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 20 }}>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Image Duration (s)</label>
                  <input
                    type="number"
                    min={1}
                    max={30}
                    step={0.5}
                    value={defaultDur}
                    onChange={(e) => {
                      setDefaultDur(Number(e.target.value));
                    }}
                    style={{ width: "100%", padding: "6px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Crossfade (0–1 s)</label>
                  <input
                    type="number"
                    min={0}
                    max={1}
                    step={0.1}
                    value={crossfade}
                    onChange={(e) => {
                      setCrossfade(Number(e.target.value));
                    }}
                    style={{ width: "100%", padding: "6px 10px", background: "var(--color-bg)", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4 }}
                  />
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button
                  type="button"
                  onClick={() => {
                    setSettingsOpen(false);
                  }}
                  style={{ padding: "8px 14px", background: "transparent", border: "1px solid var(--color-border, #444)", color: "inherit", borderRadius: 4, cursor: "pointer" }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  style={{ padding: "8px 16px", background: "var(--color-accent, #4f8cf6)", color: "#fff", border: "none", borderRadius: 4, cursor: "pointer" }}
                >
                  Save Settings
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Fullscreen Player Modal */}
      {playing && (
        <ProjectPlayer
          project={project}
          initialSlideIndex={activeSlideIndex}
          onClose={() => {
            setPlaying(false);
          }}
        />
      )}
    </div>
  );
}
