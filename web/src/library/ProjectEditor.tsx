import { useEffect, useRef, useState } from "react";
import { getJson, send } from "../api";
import { AutoPlaceModal } from "./AutoPlaceModal";
import { CustomLayoutEditor } from "./CustomLayoutEditor";
import { EditorHeader } from "./EditorHeader";
import { ExportDialog } from "./ExportDialog";
import { LibraryDrawer } from "./LibraryDrawer";
import { PanelInspector } from "./PanelInspector";
import { PanelRuleModal } from "./PanelRuleModal";
import { ProjectPlayer } from "./ProjectPlayer";
import { ProjectSettingsModal } from "./ProjectSettingsModal";
import { SlideCanvas } from "./SlideCanvas";
import { SlideStrip } from "./SlideStrip";
import type { Nav } from "./Chrome";
import type { Project, ProjectPanel, ProjectPanelGeometry, ProjectSlide } from "./types";
import { LoadingInline } from "./Loading";
import { MediaPreviewModal } from "./MediaPreviewModal";

interface Props {
  projectId: number;
  onNavigate: (nav: Nav) => void;
  onToast: (message: string, undoBatchId?: string) => void;
}

export function ProjectEditor({ projectId, onNavigate, onToast }: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [loadFailedId, setLoadFailedId] = useState<number | null>(null);
  const [activeSlideIndex, setActiveSlideIndex] = useState(0);
  const [selectedPanelId, setSelectedPanelId] = useState<number | null>(null);
  const [libraryOpen, setLibraryOpen] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [previewMediaId, setPreviewMediaId] = useState<number | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [customLayoutOpen, setCustomLayoutOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [autoPlaceOpen, setAutoPlaceOpen] = useState(false);
  const [keepManualPicks, setKeepManualPicks] = useState(true);
  const [editingRulePanel, setEditingRulePanel] = useState<ProjectPanel | null>(null);

  const onToastRef = useRef(onToast);
  useEffect(() => {
    onToastRef.current = onToast;
  }, [onToast]);

  useEffect(() => {
    let cancelled = false;
    getJson<Project>(`/api/projects/${String(projectId)}`)
      .then((p) => {
        if (!cancelled) {
          setProject(p);
          setLoadFailedId(null);
          setActiveSlideIndex(0);
          setSelectedPanelId(null);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setLoadFailedId(projectId);
          onToastRef.current("Failed to load project");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  const loadedProject = project?.id === projectId ? project : null;

  if (!loadedProject) {
    return (
      <div className="projects-loading">
        {loadFailedId === projectId ? "Could not load project." : <LoadingInline label="Loading project…" />}
      </div>
    );
  }

  const base = `/api/projects/${String(projectId)}`;
  const safeSlideIndex = Math.min(activeSlideIndex, Math.max(0, loadedProject.slides.length - 1));
  const currentSlide: ProjectSlide | undefined = loadedProject.slides[safeSlideIndex] ?? loadedProject.slides[0];
  const selectedPanel = currentSlide?.panels.find((p) => p.id === selectedPanelId) ?? null;
  const hasEmptyPanels = loadedProject.slides.some((s) => s.panels.some((pa) => !pa.media || pa.source_deleted));

  const mutate = async (
    method: "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    body: unknown,
    errorMsg: string,
    onSuccess?: (updated: Project) => void,
  ): Promise<boolean> => {
    try {
      const updated = await send<Project>(method, path, body);
      setProject(updated);
      onSuccess?.(updated);
      return true;
    } catch {
      onToast(errorMsg);
      return false;
    }
  };

  const addSlide = () =>
    mutate(
      "POST",
      `${base}/slides`,
      { layout_preset: currentSlide?.layout_preset ?? "row-3", custom_layout: currentSlide?.custom_layout ?? undefined },
      "Failed to add slide",
      (updated) => {
        setActiveSlideIndex(updated.slides.length - 1);
        setSelectedPanelId(null);
        onToast("Added slide");
      },
    );

  const duplicateSlide = (slideId: number) =>
    mutate("POST", `${base}/slides/${String(slideId)}/duplicate`, {}, "Failed to duplicate slide", () => {
      setActiveSlideIndex(safeSlideIndex + 1);
      setSelectedPanelId(null);
      onToast("Duplicated slide");
    });

  const deleteSlide = async (slideId: number): Promise<boolean> => {
    if (loadedProject.slides.length <= 1) {
      onToast("Projects must have at least one slide");
      return false;
    }
    return mutate("DELETE", `${base}/slides/${String(slideId)}`, undefined, "Failed to delete slide", () => {
      setActiveSlideIndex(Math.max(0, safeSlideIndex - 1));
      setSelectedPanelId(null);
      onToast("Deleted slide");
    });
  };

  const reorderSlides = (slideIds: number[], nextActiveSlideId: number) =>
    mutate("POST", `${base}/slides/reorder`, { slide_ids: slideIds }, "Failed to reorder slides", (updated) => {
      const nextIdx = updated.slides.findIndex((s) => s.id === nextActiveSlideId);
      if (nextIdx >= 0) setActiveSlideIndex(nextIdx);
    });

  const changeLayout = async (preset: string, customLayout?: ProjectPanelGeometry[]): Promise<boolean> => {
    if (!currentSlide) return false;
    return mutate(
      "PATCH",
      `${base}/slides/${String(currentSlide.id)}`,
      { layout_preset: preset, custom_layout: customLayout ?? null },
      "Failed to change layout",
      () => {
        setSelectedPanelId(null);
      },
    );
  };

  const updateSlideDuration = async (duration: number | null): Promise<boolean> => {
    if (!currentSlide) return false;
    return mutate(
      "PATCH",
      `${base}/slides/${String(currentSlide.id)}`,
      { duration_override: duration },
      "Failed to update duration",
    );
  };

  const fillSlide = async (mediaIds: number[]): Promise<boolean> => {
    if (!currentSlide || mediaIds.length === 0) return false;
    return mutate(
      "POST",
      `${base}/slides/${String(currentSlide.id)}/fill`,
      { media_ids: mediaIds },
      "Failed to fill slide",
      () => {
        onToast(`Placed ${String(mediaIds.length)} item${mediaIds.length === 1 ? "" : "s"} in slide`);
      },
    );
  };

  const updatePanel = (panelId: number, updates: Record<string, unknown>) =>
    mutate("PATCH", `${base}/panels/${String(panelId)}`, updates, "Failed to update panel");

  const removeFromTray = (trayId: number) =>
    mutate("DELETE", `${base}/tray/${String(trayId)}`, undefined, "Failed to remove item from tray");

  const runWrapped = async (
    path: string,
    body: unknown,
    errorMsg: string,
    successMsg: (res: { project: Project; filled_count?: number; swapped_media_id?: number | null }) => string,
  ) => {
    try {
      const res = await send<{ project: Project; filled_count?: number; swapped_media_id?: number | null }>("POST", path, body);
      setProject(res.project);
      onToast(successMsg(res));
    } catch {
      onToast(errorMsg);
    }
  };

  const swapPanel = (panelId: number) =>
    runWrapped(`${base}/panels/${String(panelId)}/swap`, {}, "Failed to swap media", (res) =>
      res.swapped_media_id == null ? "No other match for this panel" : "Swapped panel media",
    );

  const autoFillPanel = (panelId: number) =>
    runWrapped(`${base}/panels/${String(panelId)}/auto-fill`, {}, "Failed to auto-fill panel", () => "Auto-filled panel");

  const reshuffle = () =>
    runWrapped(
      `${base}/reshuffle`,
      { slide_id: currentSlide?.id, keep_manual_picks: keepManualPicks },
      "Failed to reshuffle",
      () => "Reshuffled unlocked panels",
    );

  const autoFillEmpty = () =>
    runWrapped(
      `${base}/auto-fill-empty`,
      {},
      "Failed to auto-fill empty panels",
      (res) => `Auto-filled ${String(res.filled_count ?? 0)} empty panels`,
    );

  return (
    <div className="project-editor">
      <EditorHeader
        project={loadedProject}
        currentSlide={currentSlide}
        libraryOpen={libraryOpen}
        hasEmptyPanels={hasEmptyPanels}
        onBack={() => {
          onNavigate({ view: "projects", folderId: null, flat: false });
        }}
        onToggleLibrary={() => {
          setLibraryOpen((open) => !open);
        }}
        onSelectPreset={(presetId) => {
          void changeLayout(presetId);
        }}
        onOpenCustomLayout={() => {
          setCustomLayoutOpen(true);
        }}
        onOpenAutoPlace={() => {
          setAutoPlaceOpen(true);
        }}
        onReshuffle={() => {
          void reshuffle();
        }}
        onAutoFillEmpty={() => {
          void autoFillEmpty();
        }}
        onOpenSettings={() => {
          setSettingsOpen(true);
        }}
        onOpenExport={() => {
          setExportOpen(true);
        }}
        onPlay={() => {
          setPlaying(true);
        }}
      />

      <div className="editor-workspace">
        {libraryOpen && <LibraryDrawer onFillSlide={fillSlide} onPreviewMedia={setPreviewMediaId} />}

        {currentSlide && (
          <SlideCanvas
            project={loadedProject}
            slide={currentSlide}
            selectedPanelId={selectedPanel?.id ?? null}
            onSelectPanel={setSelectedPanelId}
            onUpdatePanel={updatePanel}
            onSwapPanel={swapPanel}
            onAutoFillPanel={autoFillPanel}
            onEditPanelRule={setEditingRulePanel}
            onRemoveFromTray={removeFromTray}
            onPreviewMedia={setPreviewMediaId}
          />
        )}

        {selectedPanel && (
          <PanelInspector
            panel={selectedPanel}
            defaultFit={loadedProject.default_fit}
            onUpdatePanel={updatePanel}
            onSwapPanel={swapPanel}
            onAutoFillPanel={autoFillPanel}
            onEditPanelRule={setEditingRulePanel}
            onClose={() => {
              setSelectedPanelId(null);
            }}
          />
        )}
      </div>

      <SlideStrip
        slides={loadedProject.slides}
        activeSlideIndex={safeSlideIndex}
        onSelectSlide={(idx) => {
          setActiveSlideIndex(idx);
          setSelectedPanelId(null);
        }}
        onAddSlide={addSlide}
        onDuplicateSlide={duplicateSlide}
        onDeleteSlide={deleteSlide}
        onReorderSlides={reorderSlides}
        onUpdateDuration={updateSlideDuration}
      />

      {autoPlaceOpen && currentSlide && (
        <AutoPlaceModal
          projectId={projectId}
          slide={currentSlide}
          keepManualPicks={keepManualPicks}
          onKeepManualPicksChange={setKeepManualPicks}
          onApplied={(updated, msg) => {
            setProject(updated);
            onToast(msg);
          }}
          onError={onToast}
          onClose={() => {
            setAutoPlaceOpen(false);
          }}
        />
      )}

      {editingRulePanel && (
        <PanelRuleModal
          panel={editingRulePanel}
          onSave={async (panelId, updates) => {
            const ok = await updatePanel(panelId, updates);
            if (ok) onToast("Saved panel rule");
            return ok;
          }}
          onClose={() => {
            setEditingRulePanel(null);
          }}
        />
      )}

      {settingsOpen && (
        <ProjectSettingsModal
          project={loadedProject}
          onSave={(updates) =>
            mutate("PATCH", base, updates, "Failed to save settings", () => {
              onToast("Saved project settings");
            })
          }
          onClose={() => {
            setSettingsOpen(false);
          }}
        />
      )}

      {customLayoutOpen && currentSlide && (
        <CustomLayoutEditor
          canvasWidth={loadedProject.width}
          canvasHeight={loadedProject.height}
          initialPanels={currentSlide.panels.map((p) => p.geometry)}
          onApply={async (panels) => {
            const ok = await changeLayout("custom", panels);
            if (ok) onToast("Applied custom layout");
            return ok;
          }}
          onToast={onToast}
          onClose={() => {
            setCustomLayoutOpen(false);
          }}
        />
      )}

      {exportOpen && (
        <ExportDialog
          project={loadedProject}
          activeSlideIndex={safeSlideIndex}
          onClose={() => {
            setExportOpen(false);
          }}
          onToast={onToast}
        />
      )}

      {previewMediaId !== null && (
        <MediaPreviewModal
          mediaId={previewMediaId}
          onClose={() => {
            setPreviewMediaId(null);
          }}
        />
      )}
      {playing && (
        <ProjectPlayer
          project={loadedProject}
          initialSlideIndex={safeSlideIndex}
          onClose={() => {
            setPlaying(false);
          }}
        />
      )}
    </div>
  );
}
