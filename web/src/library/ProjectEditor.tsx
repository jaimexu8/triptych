import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { ExportDialog } from "./ExportDialog";
import { ProjectPlayer } from "./ProjectPlayer";
import type { Nav } from "./Chrome";
import type { AutoPlacePreview, Project, ProjectPanel, ProjectSlide } from "./types";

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
  const [exportOpen, setExportOpen] = useState(false);
  const [selectedPanelId, setSelectedPanelId] = useState<number | null>(null);

  // Auto-placement modal & state
  const [autoPlaceOpen, setAutoPlaceOpen] = useState(false);
  const [autoPlaceScope, setAutoPlaceScope] = useState<"current" | "append_n" | "append_until_exhausted">("current");
  const [appendCount, setAppendCount] = useState(3);
  const [noRepeats, setNoRepeats] = useState(true);
  const [sharedPools, setSharedPools] = useState(true);
  const [keepManualPicks, setKeepManualPicks] = useState(true);
  const [inheritLibraryFilter, setInheritLibraryFilter] = useState(false);
  const [libraryFilter, setLibraryFilter] = useState("");
  const [panelRulesDraft, setPanelRulesDraft] = useState<
    Record<number, { rule: string; pick_order: "random" | "name" | "date" | "duration" }>
  >({});
  const [previewData, setPreviewData] = useState<AutoPlacePreview | null>(null);
  const [autoPlaceRunning, setAutoPlaceRunning] = useState(false);

  // Single panel rule edit modal
  const [editingPanel, setEditingPanel] = useState<ProjectPanel | null>(null);
  const [singleRule, setSingleRule] = useState("");
  const [singlePickOrder, setSinglePickOrder] = useState<"random" | "name" | "date" | "duration">("random");
  const [singleLocked, setSingleLocked] = useState(false);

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
      void updatePanel(panelId, { media_id: mediaId, manual_pick: true });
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

  // Auto-placement actions
  const openAutoPlace = () => {
    if (!currentSlide) return;
    const draft: Record<number, { rule: string; pick_order: "random" | "name" | "date" | "duration" }> = {};
    for (const pa of currentSlide.panels) {
      draft[pa.panel_index] = {
        rule: pa.rule ?? "",
        pick_order: pa.pick_order,
      };
    }
    setPanelRulesDraft(draft);
    setAutoPlaceOpen(true);
    void fetchPreview(draft, noRepeats, sharedPools, inheritLibraryFilter ? libraryFilter : "");
  };

  const fetchPreview = async (
    draft: Record<number, { rule: string; pick_order: "random" | "name" | "date" | "duration" }>,
    nr: boolean,
    sp: boolean,
    filt: string,
  ) => {
    if (!currentSlide) return;
    try {
      const res = await send<AutoPlacePreview>("POST", `/api/projects/${String(projectId)}/auto-place/preview`, {
        slide_id: currentSlide.id,
        panel_rules: draft,
        shared_pools: sp,
        no_repeats: nr,
        library_filter: filt.trim() || undefined,
      });
      setPreviewData(res);
    } catch {
      // preview error ignored
    }
  };

  const runAutoPlace = async () => {
    if (!currentSlide) return;
    setAutoPlaceRunning(true);
    try {
      const res = await send<{ project: Project; warnings: string[]; slides_added: number }>(
        "POST",
        `/api/projects/${String(projectId)}/auto-place`,
        {
          slide_id: currentSlide.id,
          scope: autoPlaceScope,
          count: appendCount,
          no_repeats: noRepeats,
          shared_pools: sharedPools,
          keep_manual_picks: keepManualPicks,
          library_filter: inheritLibraryFilter && libraryFilter.trim() ? libraryFilter.trim() : undefined,
          panel_rules: panelRulesDraft,
        },
      );
      setProject(res.project);
      setAutoPlaceOpen(false);
      if (res.warnings.length > 0) {
        onToast(`Auto-placed with ${String(res.warnings.length)} warning(s)`);
      } else {
        onToast(res.slides_added > 0 ? `Auto-placed ${String(res.slides_added)} slides` : "Auto-placed slide");
      }
    } catch {
      onToast("Failed to run auto-placement");
    } finally {
      setAutoPlaceRunning(false);
    }
  };

  const swapPanel = async (panelId: number) => {
    try {
      const res = await send<{ project: Project; swapped_media_id: number | null }>(
        "POST",
        `/api/projects/${String(projectId)}/panels/${String(panelId)}/swap`,
        {},
      );
      setProject(res.project);
      onToast("Swapped panel media");
    } catch {
      onToast("Failed to swap media");
    }
  };

  const reshuffle = async () => {
    try {
      const res = await send<{ project: Project }>("POST", `/api/projects/${String(projectId)}/reshuffle`, {
        slide_id: currentSlide?.id,
        keep_manual_picks: keepManualPicks,
      });
      setProject(res.project);
      onToast("Reshuffled unlocked panels");
    } catch {
      onToast("Failed to reshuffle");
    }
  };

  const autoFillPanel = async (panelId: number) => {
    try {
      const res = await send<{ project: Project }>(
        "POST",
        `/api/projects/${String(projectId)}/panels/${String(panelId)}/auto-fill`,
        {},
      );
      setProject(res.project);
      onToast("Auto-filled panel");
    } catch {
      onToast("Failed to auto-fill panel");
    }
  };

  const autoFillEmpty = async () => {
    try {
      const res = await send<{ project: Project; filled_count: number }>(
        "POST",
        `/api/projects/${String(projectId)}/auto-fill-empty`,
        {},
      );
      setProject(res.project);
      onToast(`Auto-filled ${String(res.filled_count)} empty panels`);
    } catch {
      onToast("Failed to auto-fill empty panels");
    }
  };

  const openPanelRuleModal = (panel: ProjectPanel) => {
    setEditingPanel(panel);
    setSingleRule(panel.rule ?? "");
    setSinglePickOrder(panel.pick_order);
    setSingleLocked(panel.locked);
  };

  const saveSinglePanelRule = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!editingPanel) return;
    try {
      await updatePanel(editingPanel.id, {
        rule: singleRule.trim() || null,
        pick_order: singlePickOrder,
        locked: singleLocked,
      });
      setEditingPanel(null);
      onToast("Saved panel rule");
    } catch {
      onToast("Failed to save panel rule");
    }
  };

  if (loading || !project) {
    return <div style={{ padding: 40, textAlign: "center", color: "var(--color-text-muted)" }}>Loading project…</div>;
  }

  const hasEmptyPanels = project.slides.some((s) => s.panels.some((pa) => !pa.media || pa.source_deleted));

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

        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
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

          {/* Auto-Placement Action Buttons */}
          <button
            className="btn-autoplace"
            onClick={openAutoPlace}
            style={{
              padding: "6px 12px",
              background: "rgba(79, 140, 246, 0.15)",
              border: "1px solid var(--color-accent, #4f8cf6)",
              color: "#7cb3ff",
              borderRadius: 4,
              cursor: "pointer",
              fontSize: 13,
              fontWeight: 500,
            }}
            title="Auto-place media using panel rules"
          >
            ⚡ Auto-Place
          </button>

          <button
            className="btn-reshuffle"
            onClick={() => void reshuffle()}
            style={{
              padding: "6px 12px",
              background: "transparent",
              border: "1px solid var(--color-border, #444)",
              color: "inherit",
              borderRadius: 4,
              cursor: "pointer",
              fontSize: 13,
            }}
            title="Reshuffle unlocked panels with new random matches"
          >
            🎲 Reshuffle
          </button>

          {hasEmptyPanels && (
            <button
              className="btn-autofill-empty"
              onClick={() => void autoFillEmpty()}
              style={{
                padding: "6px 12px",
                background: "rgba(255, 170, 0, 0.15)",
                border: "1px solid #fa0",
                color: "#ffc04d",
                borderRadius: 4,
                cursor: "pointer",
                fontSize: 13,
              }}
              title="Auto-fill all empty or deleted panels across project"
            >
              🪄 Auto-Fill Empty
            </button>
          )}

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
            className="btn-export"
            onClick={() => {
              setExportOpen(true);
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
            title="Export project as image, PDF, or video"
          >
            📤 Export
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
                            background: "rgba(0,0,0,0.75)",
                            padding: "3px 6px",
                            borderRadius: 4,
                            zIndex: 10,
                          }}
                        >
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              void updatePanel(panel.id, { locked: !panel.locked });
                            }}
                            title={panel.locked ? "Locked: preserved across auto-place & reshuffle" : "Unlocked: click to lock"}
                            style={{
                              background: panel.locked ? "rgba(255,180,0,0.25)" : "transparent",
                              color: panel.locked ? "#ffcc00" : "#fff",
                              border: "none",
                              cursor: "pointer",
                              fontSize: 11,
                              borderRadius: 2,
                              padding: "2px 4px",
                            }}
                          >
                            {panel.locked ? "🔒" : "🔓"}
                          </button>
                          <button
                            className="btn-swap"
                            onClick={(e) => {
                              e.stopPropagation();
                              void swapPanel(panel.id);
                            }}
                            title="Swap with next matching media"
                            style={{ background: "transparent", border: "none", color: "#fff", cursor: "pointer", fontSize: 11 }}
                          >
                            🔄 Swap
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              openPanelRuleModal(panel);
                            }}
                            title={panel.rule ? `Rule: ${panel.rule}` : "Set rule"}
                            style={{
                              background: panel.rule ? "rgba(79,140,246,0.3)" : "transparent",
                              color: panel.rule ? "#7cb3ff" : "#fff",
                              border: "none",
                              cursor: "pointer",
                              fontSize: 11,
                              borderRadius: 2,
                              padding: "2px 4px",
                            }}
                          >
                            ⚙ Rule
                          </button>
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

                        {/* Rule Badge (Bottom Left) */}
                        {panel.rule && (
                          <div
                            style={{
                              position: "absolute",
                              bottom: 6,
                              left: 6,
                              background: "rgba(0,0,0,0.7)",
                              color: "#7cb3ff",
                              fontSize: 10,
                              padding: "2px 6px",
                              borderRadius: 3,
                              pointerEvents: "none",
                              maxWidth: "80%",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                            }}
                          >
                            {panel.rule}
                          </div>
                        )}
                      </div>
                    ) : panel.source_deleted ? (
                      <div style={{ textAlign: "center", color: "#f66", padding: 8 }}>
                        <div style={{ fontSize: 18, marginBottom: 4 }}>⚠️</div>
                        <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 6 }}>Source deleted</div>
                        <div style={{ display: "flex", gap: 6, justifyContent: "center" }}>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              void autoFillPanel(panel.id);
                            }}
                            style={{
                              padding: "3px 8px",
                              background: "var(--color-accent, #4f8cf6)",
                              color: "#fff",
                              border: "none",
                              borderRadius: 4,
                              fontSize: 11,
                              cursor: "pointer",
                            }}
                          >
                            🪄 Auto-Fill
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              openPanelRuleModal(panel);
                            }}
                            style={{
                              padding: "3px 8px",
                              background: "transparent",
                              color: "inherit",
                              border: "1px solid var(--color-border, #444)",
                              borderRadius: 4,
                              fontSize: 11,
                              cursor: "pointer",
                            }}
                          >
                            ⚙ Rule
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div style={{ textAlign: "center", color: "var(--color-text-muted)", padding: 8 }}>
                        <div style={{ fontSize: 20, marginBottom: 4 }}>+</div>
                        <div style={{ fontSize: 11, marginBottom: 6 }}>Drag media here</div>
                        <div style={{ display: "flex", gap: 6, justifyContent: "center" }}>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              void autoFillPanel(panel.id);
                            }}
                            style={{
                              padding: "3px 8px",
                              background: "rgba(255,255,255,0.08)",
                              color: "inherit",
                              border: "1px solid var(--color-border, #444)",
                              borderRadius: 4,
                              fontSize: 11,
                              cursor: "pointer",
                            }}
                          >
                            🪄 Auto-Fill
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              openPanelRuleModal(panel);
                            }}
                            style={{
                              padding: "3px 8px",
                              background: "transparent",
                              color: "inherit",
                              border: "1px solid var(--color-border, #444)",
                              borderRadius: 4,
                              fontSize: 11,
                              cursor: "pointer",
                            }}
                          >
                            ⚙ Rule
                          </button>
                        </div>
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

      {/* Auto-Placement Dialog Modal */}
      {autoPlaceOpen && currentSlide && (
        <div
          className="modal-backdrop"
          onClick={() => {
            setAutoPlaceOpen(false);
          }}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.65)",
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
              width: 580,
              maxWidth: "92vw",
              maxHeight: "90vh",
              overflowY: "auto",
              border: "1px solid var(--color-border, #444)",
            }}
          >
            <h3 style={{ margin: "0 0 14px 0", display: "flex", alignItems: "center", gap: 8 }}>
              ⚡ Auto-Placement
            </h3>

            {/* Panel Rules Configuration */}
            <div style={{ marginBottom: 18 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: "var(--color-text-muted)" }}>
                Per-Panel Tag Rules & Pick Order:
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {currentSlide.panels.map((pa) => {
                  const idx = pa.panel_index;
                  const currentDraft = panelRulesDraft[idx] ?? { rule: "", pick_order: "random" };
                  const match = previewData?.panel_matches.find((m) => m.panel_index === idx);

                  return (
                    <div
                      key={pa.id}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        background: "rgba(0,0,0,0.2)",
                        padding: "8px 10px",
                        borderRadius: 6,
                        border: "1px solid var(--color-border, #333)",
                      }}
                    >
                      <span style={{ fontSize: 12, fontWeight: 600, width: 60 }}>Panel {idx + 1}:</span>
                      <input
                        type="text"
                        placeholder="e.g. is:portrait tag:sunset"
                        value={currentDraft.rule}
                        onChange={(e) => {
                          const newDraft = {
                            ...panelRulesDraft,
                            [idx]: { ...currentDraft, rule: e.target.value },
                          };
                          setPanelRulesDraft(newDraft);
                          void fetchPreview(newDraft, noRepeats, sharedPools, inheritLibraryFilter ? libraryFilter : "");
                        }}
                        style={{
                          flex: 1,
                          padding: "5px 8px",
                          background: "var(--color-bg)",
                          border: "1px solid var(--color-border, #444)",
                          color: "inherit",
                          borderRadius: 4,
                          fontSize: 12,
                        }}
                      />
                      <select
                        value={currentDraft.pick_order}
                        onChange={(e) => {
                          const newDraft = {
                            ...panelRulesDraft,
                            [idx]: {
                              ...currentDraft,
                              pick_order: e.target.value as "random" | "name" | "date" | "duration",
                            },
                          };
                          setPanelRulesDraft(newDraft);
                          void fetchPreview(newDraft, noRepeats, sharedPools, inheritLibraryFilter ? libraryFilter : "");
                        }}
                        style={{
                          padding: "5px 6px",
                          background: "var(--color-bg)",
                          border: "1px solid var(--color-border, #444)",
                          color: "inherit",
                          borderRadius: 4,
                          fontSize: 12,
                        }}
                      >
                        <option value="random">Random (seeded)</option>
                        <option value="name">By name</option>
                        <option value="date">By date</option>
                        <option value="duration">By duration</option>
                      </select>
                      <span
                        style={{
                          fontSize: 11,
                          color: match && match.match_count > 0 ? "var(--color-text-muted)" : "#f66",
                          minWidth: 64,
                          textAlign: "right",
                        }}
                      >
                        {match !== undefined ? `${String(match.match_count)} match` : "…"}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Run Settings */}
            <div style={{ marginBottom: 18 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: "var(--color-text-muted)" }}>
                Run Settings:
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 12 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="radio"
                    name="scope"
                    checked={autoPlaceScope === "current"}
                    onChange={() => {
                      setAutoPlaceScope("current");
                    }}
                  />
                  Fill current slide
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="radio"
                    name="scope"
                    checked={autoPlaceScope === "append_n"}
                    onChange={() => {
                      setAutoPlaceScope("append_n");
                    }}
                  />
                  Append
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={appendCount}
                    onChange={(e) => {
                      setAppendCount(Math.max(1, Number(e.target.value)));
                    }}
                    style={{
                      width: 50,
                      padding: "2px 6px",
                      background: "var(--color-bg)",
                      border: "1px solid var(--color-border, #444)",
                      color: "inherit",
                      borderRadius: 4,
                      fontSize: 12,
                    }}
                  />
                  slide(s)
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="radio"
                    name="scope"
                    checked={autoPlaceScope === "append_until_exhausted"}
                    onChange={() => {
                      setAutoPlaceScope("append_until_exhausted");
                    }}
                  />
                  Append slides until any panel rule has no matches left
                </label>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={noRepeats}
                    onChange={(e) => {
                      setNoRepeats(e.target.checked);
                      void fetchPreview(panelRulesDraft, e.target.checked, sharedPools, inheritLibraryFilter ? libraryFilter : "");
                    }}
                  />
                  No repeats (file appears at most once per project)
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={sharedPools}
                    onChange={(e) => {
                      setSharedPools(e.target.checked);
                      void fetchPreview(panelRulesDraft, noRepeats, e.target.checked, inheritLibraryFilter ? libraryFilter : "");
                    }}
                  />
                  Shared pools (panels with same rule draw from one pool)
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={keepManualPicks}
                    onChange={(e) => {
                      setKeepManualPicks(e.target.checked);
                    }}
                  />
                  Keep manual picks & locked panels
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={inheritLibraryFilter}
                    onChange={(e) => {
                      setInheritLibraryFilter(e.target.checked);
                      void fetchPreview(panelRulesDraft, noRepeats, sharedPools, e.target.checked ? libraryFilter : "");
                    }}
                  />
                  Inherit library filter
                </label>
                {inheritLibraryFilter && (
                  <input
                    type="text"
                    placeholder="Additional filter e.g. type:image modified<30d"
                    value={libraryFilter}
                    onChange={(e) => {
                      setLibraryFilter(e.target.value);
                      void fetchPreview(panelRulesDraft, noRepeats, sharedPools, e.target.value);
                    }}
                    style={{
                      marginTop: 4,
                      padding: "5px 8px",
                      background: "var(--color-bg)",
                      border: "1px solid var(--color-border, #444)",
                      color: "inherit",
                      borderRadius: 4,
                      fontSize: 12,
                    }}
                  />
                )}
              </div>
            </div>

            {/* Preview Summary */}
            {previewData && (
              <div
                style={{
                  padding: "10px 14px",
                  background: "rgba(0,0,0,0.3)",
                  borderRadius: 6,
                  marginBottom: 18,
                  fontSize: 12,
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: 4 }}>
                  Maximum full slides possible:{" "}
                  <span style={{ color: "var(--color-accent, #4f8cf6)" }}>{previewData.max_full_slides}</span>
                </div>
                {previewData.warnings.map((w) => (
                  <div key={w} style={{ color: "#f88", marginTop: 2 }}>
                    ⚠️ {w}
                  </div>
                ))}
              </div>
            )}

            {/* Modal Actions */}
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
              <button
                type="button"
                onClick={() => {
                  setAutoPlaceOpen(false);
                }}
                style={{
                  padding: "8px 14px",
                  background: "transparent",
                  border: "1px solid var(--color-border, #444)",
                  color: "inherit",
                  borderRadius: 4,
                  cursor: "pointer",
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn-run-autoplace"
                disabled={autoPlaceRunning}
                onClick={() => void runAutoPlace()}
                style={{
                  padding: "8px 18px",
                  background: "var(--color-accent, #4f8cf6)",
                  color: "#fff",
                  border: "none",
                  borderRadius: 4,
                  cursor: "pointer",
                  fontWeight: 500,
                }}
              >
                {autoPlaceRunning ? "Running…" : "Run Auto-Placement"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Single Panel Rule Modal */}
      {editingPanel && (
        <div
          className="modal-backdrop"
          onClick={() => {
            setEditingPanel(null);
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
              padding: 22,
              borderRadius: 8,
              width: 440,
              maxWidth: "90vw",
              border: "1px solid var(--color-border, #444)",
            }}
          >
            <h4 style={{ margin: "0 0 14px 0" }}>Panel {editingPanel.panel_index + 1} Rule</h4>
            <form onSubmit={(e) => void saveSinglePanelRule(e)}>
              <div style={{ marginBottom: 12 }}>
                <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Tag Rule</label>
                <input
                  type="text"
                  placeholder="e.g. is:portrait tag:sunset"
                  value={singleRule}
                  onChange={(e) => {
                    setSingleRule(e.target.value);
                  }}
                  style={{
                    width: "100%",
                    padding: "6px 10px",
                    background: "var(--color-bg)",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    fontSize: 13,
                  }}
                />
              </div>

              <div style={{ marginBottom: 14 }}>
                <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>Pick Order</label>
                <select
                  value={singlePickOrder}
                  onChange={(e) => {
                    setSinglePickOrder(e.target.value as "random" | "name" | "date" | "duration");
                  }}
                  style={{
                    width: "100%",
                    padding: "6px 10px",
                    background: "var(--color-bg)",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    fontSize: 13,
                  }}
                >
                  <option value="random">Random (seeded)</option>
                  <option value="name">By name</option>
                  <option value="date">By date</option>
                  <option value="duration">By duration</option>
                </select>
              </div>

              <div style={{ marginBottom: 18 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={singleLocked}
                    onChange={(e) => {
                      setSingleLocked(e.target.checked);
                    }}
                  />
                  Lock panel (prevent replacement during auto-placement & reshuffle)
                </label>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button
                  type="button"
                  onClick={() => {
                    setEditingPanel(null);
                  }}
                  style={{
                    padding: "6px 12px",
                    background: "transparent",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  style={{
                    padding: "6px 14px",
                    background: "var(--color-accent, #4f8cf6)",
                    color: "#fff",
                    border: "none",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Save
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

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

      {/* Export Modal */}
      {exportOpen && (
        <ExportDialog
          project={project}
          activeSlideIndex={activeSlideIndex}
          onClose={() => {
            setExportOpen(false);
          }}
          onToast={onToast}
        />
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
