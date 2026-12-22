import { useCallback, useEffect, useId, useRef, useState, type SyntheticEvent } from "react";
import { ApiError, getJson, send } from "../api";
import { AutoPlaceModal } from "./AutoPlaceModal";
import { ClipInspector } from "./ClipInspector";
import { CustomLayoutEditor } from "./CustomLayoutEditor";
import { EditorHeader } from "./EditorHeader";
import { ExportDialog } from "./ExportDialog";
import { ConfirmModal } from "./FileModals";
import { bindingOf, isTyping } from "./keymap";
import { LibraryDrawer } from "./LibraryDrawer";
import { Modal } from "./Modal";
import { PaneSplitter } from "./PaneSplitter";
import { PanelInspector } from "./PanelInspector";
import { PanelRuleModal } from "./PanelRuleModal";
import { ProjectPlayer } from "./ProjectPlayer";
import { ProjectSettingsModal } from "./ProjectSettingsModal";
import { SceneCanvas, type ScrubPreview } from "./SceneCanvas";
import { SlideCanvas } from "./SlideCanvas";
import { SlideStrip } from "./SlideStrip";
import { Timeline } from "./Timeline";
import { findClip, sceneAt } from "./timelineModel";
import { TimelinePlayer } from "./TimelinePlayer";
import { TrimBar } from "./TrimBar";
import { useVideoDuration } from "./useVideoDuration";
import type { Nav } from "./Chrome";
import type { Project, ProjectClip, ProjectPanel, ProjectPanelGeometry, ProjectSlide } from "./types";
import { LoadingInline } from "./Loading";
import { MediaPreviewModal } from "./MediaPreviewModal";

interface Props {
  projectId: number;
  onNavigate: (nav: Nav) => void;
  onToast: (message: string, undoBatchId?: string) => void;
  onRenamed?: (name: string) => void;
  onDeleted?: () => void;
}

interface HistoryResult {
  result: { description: string | null };
  project: Project;
}

const MIN_TIMELINE_HEIGHT = 48;
const MIN_WORKSPACE_HEIGHT = 160;
let rememberedTimelineHeight: number | null = null;

function refusal(err: unknown, fallback: string): string {
  return err instanceof ApiError && (err.status === 409 || err.status === 422) ? err.message : fallback;
}

function plural(n: number, noun: string): string {
  return `${String(n)} ${noun}${n === 1 ? "" : "s"}`;
}

export function ProjectEditor({ projectId, onNavigate, onToast, onRenamed, onDeleted }: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [loadFailedId, setLoadFailedId] = useState<number | null>(null);
  const [activeSlideIndex, setActiveSlideIndex] = useState(0);
  const [selectedPanelId, setSelectedPanelId] = useState<number | null>(null);
  const [selectedClipId, setSelectedClipId] = useState<number | null>(null);
  const [playhead, setPlayhead] = useState(0);
  const [scrub, setScrub] = useState<ScrubPreview | null>(null);
  const [libraryOpen, setLibraryOpen] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [previewMediaId, setPreviewMediaId] = useState<number | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [customLayoutOpen, setCustomLayoutOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [autoPlaceOpen, setAutoPlaceOpen] = useState(false);
  const [keepManualPicks, setKeepManualPicks] = useState(true);
  const [editingRulePanel, setEditingRulePanel] = useState<ProjectPanel | null>(null);
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameVal, setRenameVal] = useState("");
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [metaBusy, setMetaBusy] = useState(false);
  const [timelineHeight, setTimelineHeight] = useState(rememberedTimelineHeight);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const timelinePaneRef = useRef<HTMLDivElement>(null);
  const renameInputId = useId();
  const busyHistory = useRef(false);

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
          setSelectedClipId(null);
          setPlayhead(0);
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
  const base = `/api/projects/${String(projectId)}`;

  const stepHistory = useCallback(
    async (direction: "undo" | "redo") => {
      if (busyHistory.current) return;
      busyHistory.current = true;
      try {
        const res = await send<HistoryResult>("POST", `${base}/${direction}`);
        setProject(res.project);
        setScrub(null);
        if (res.result.description === null) onToastRef.current(direction === "undo" ? "Nothing to undo" : "Nothing to redo");
      } catch {
        onToastRef.current(direction === "undo" ? "Undo failed" : "Redo failed");
      } finally {
        busyHistory.current = false;
      }
    },
    [base],
  );

  const modalOpen =
    playing ||
    settingsOpen ||
    customLayoutOpen ||
    exportOpen ||
    autoPlaceOpen ||
    editingRulePanel !== null ||
    previewMediaId !== null ||
    renameOpen ||
    deleteOpen;

  const applyRename = async (e: SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    const name = renameVal.trim();
    if (!name || metaBusy) return;
    setMetaBusy(true);
    try {
      const updated = await send<Project>("PATCH", base, { name });
      setProject(updated);
      setRenameOpen(false);
      onRenamed?.(name);
      onToast(`Renamed project to "${name}"`);
    } catch (err) {
      onToast(refusal(err, "Failed to rename project"));
    } finally {
      setMetaBusy(false);
    }
  };

  const confirmDelete = async () => {
    if (metaBusy || !loadedProject) return;
    setMetaBusy(true);
    try {
      await send("DELETE", base);
      onToast(`Deleted project "${loadedProject.name}"`);
      onDeleted?.();
      onNavigate({ view: "projects", folderId: null, flat: false });
    } catch (err) {
      onToast(refusal(err, "Failed to delete project"));
    } finally {
      setMetaBusy(false);
      setDeleteOpen(false);
    }
  };

  const isVideo = loadedProject?.kind === "video";
  const scene = loadedProject && isVideo ? sceneAt(loadedProject, playhead) : null;
  const selected = loadedProject && selectedClipId !== null ? findClip(loadedProject, selectedClipId) : null;
  const selectedVideo = selected?.clip.media?.type === "video" ? selected.clip.media : null;
  const sourceDuration = useVideoDuration(
    selectedVideo?.id ?? null,
    selectedVideo?.duration ?? null,
    selectedVideo?.ext ?? null,
  );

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
    } catch (err) {
      onToast(refusal(err, errorMsg));
      return false;
    }
  };

  const deleteClip = (clipId: number) =>
    mutate("DELETE", `${base}/clips/${String(clipId)}`, undefined, "Failed to remove clip", () => {
      if (selectedClipId === clipId) setSelectedClipId(null);
    });

  const splitSelected = () => {
    if (!selected || !loadedProject) return;
    const offset = playhead - (selected.slide.start + selected.clip.start);
    if (offset <= 0.05 || offset >= selected.clip.duration - 0.05) {
      onToast("Move the playhead inside the selected clip to split it");
      return;
    }
    void mutate("POST", `${base}/clips/${String(selected.clip.id)}/split`, { at: offset }, "Failed to split clip");
  };

  const keyHandler = useRef<(e: KeyboardEvent) => void>(() => undefined);
  const handleKey = (e: KeyboardEvent) => {
    if (!loadedProject || modalOpen || isTyping(e.target)) return;
    const binding = bindingOf(e);
    if (binding === "Mod+Z") {
      e.preventDefault();
      void stepHistory("undo");
      return;
    }
    if (binding === "Mod+Shift+Z" || binding === "Mod+Y") {
      e.preventDefault();
      void stepHistory("redo");
      return;
    }
    if (!isVideo) return;
    if ((binding === "Delete" || binding === "Backspace") && selectedClipId !== null) {
      e.preventDefault();
      void deleteClip(selectedClipId);
    } else if (binding === "S") {
      e.preventDefault();
      splitSelected();
    } else if (binding === "ArrowLeft" || binding === "ArrowRight" || binding === "Shift+ArrowLeft" || binding === "Shift+ArrowRight") {
      e.preventDefault();
      const stepSeconds = e.shiftKey ? 1 : 0.1;
      const next = playhead + (e.key === "ArrowLeft" ? -stepSeconds : stepSeconds);
      setPlayhead(Math.max(0, Math.min(loadedProject.total_duration, next)));
    } else if (binding === "Space") {
      e.preventDefault();
      setPlaying(true);
    }
  };

  useEffect(() => {
    keyHandler.current = handleKey;
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      keyHandler.current(e);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  if (!loadedProject) {
    return (
      <div className="projects-loading">
        {loadFailedId === projectId ? "Could not load project." : <LoadingInline label="Loading project…" />}
      </div>
    );
  }

  const safeSlideIndex = isVideo
    ? (scene?.index ?? 0)
    : Math.min(activeSlideIndex, Math.max(0, loadedProject.slides.length - 1));
  const currentSlide: ProjectSlide | undefined = loadedProject.slides[safeSlideIndex] ?? loadedProject.slides[0];
  const selectedPanel = currentSlide?.panels.find((p) => p.id === selectedPanelId) ?? null;
  const hasEmptyPanels = loadedProject.slides.some((s) => s.panels.some((pa) => !pa.media || pa.source_deleted));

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

  const updatePanel = (panelId: number, updates: Record<string, unknown>) =>
    mutate("PATCH", `${base}/panels/${String(panelId)}`, updates, "Failed to update panel");

  const updateSlideDuration = (slideId: number, duration: number | null) =>
    mutate("PATCH", `${base}/slides/${String(slideId)}`, { duration_override: duration }, "Failed to update duration");

  const reorderSlides = (slideIds: number[], nextActiveSlideId: number) =>
    mutate("POST", `${base}/slides/reorder`, { slide_ids: slideIds }, "Failed to reorder", (updated) => {
      const nextIdx = updated.slides.findIndex((s) => s.id === nextActiveSlideId);
      if (nextIdx >= 0) {
        setActiveSlideIndex(nextIdx);
        setPlayhead(updated.slides[nextIdx]?.start ?? 0);
      }
    });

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
    } catch (err) {
      onToast(refusal(err, errorMsg));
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

  const header = (
    <EditorHeader
      project={loadedProject}
      currentSlide={currentSlide}
      libraryOpen={libraryOpen}
      hasEmptyPanels={hasEmptyPanels}
      canUndo={loadedProject.history.can_undo}
      canRedo={loadedProject.history.can_redo}
      onUndo={() => void stepHistory("undo")}
      onRedo={() => void stepHistory("redo")}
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
      onReshuffle={() => void reshuffle()}
      onAutoFillEmpty={() => void autoFillEmpty()}
      onOpenSettings={() => {
        setSettingsOpen(true);
      }}
      onOpenExport={() => {
        setExportOpen(true);
      }}
      onPlay={() => {
        setPlaying(true);
      }}
      onRename={() => {
        setRenameVal(loadedProject.name);
        setRenameOpen(true);
      }}
      onDelete={() => {
        setDeleteOpen(true);
      }}
    />
  );

  const addClips = (panelId: number, mediaIds: number[], position: number | null) =>
    mutate("POST", `${base}/clips`, { panel_id: panelId, media_ids: mediaIds, position }, "Failed to add to the timeline", (updated) => {
      const track = updated.slides.flatMap((s) => s.panels).find((p) => p.id === panelId);
      const added = track?.clips.filter((c) => mediaIds.includes(c.media_id ?? -1)).at(-1);
      if (added) setSelectedClipId(added.id);
      setSelectedPanelId(panelId);
    });

  const selectClip = (clip: ProjectClip, panelId: number, at: number) => {
    setSelectedClipId(clip.id);
    setSelectedPanelId(panelId);
    setPlayhead(at);
  };

  const inspectorPanel = selected?.panel ?? selectedPanel;

  const resizeTimeline = (height: number | null) => {
    rememberedTimelineHeight = height;
    setTimelineHeight(height);
  };
  const maxTimelineHeight = () =>
    (workspaceRef.current?.clientHeight ?? 0) + (timelinePaneRef.current?.clientHeight ?? 0) - MIN_WORKSPACE_HEIGHT;

  const body = isVideo ? (
    <>
      <div className="editor-workspace" ref={workspaceRef}>
        {libraryOpen && (
          <LibraryDrawer
            mode="video"
            onAdd={async (mediaIds) => {
              const target = selectedPanel ?? currentSlide?.panels[0];
              if (!target) return false;
              const ok = await addClips(target.id, mediaIds, null);
              if (ok) onToast(`Added ${plural(mediaIds.length, "item")} to track ${String(target.panel_index + 1)}`);
              return ok;
            }}
            onPreviewMedia={setPreviewMediaId}
          />
        )}
        {currentSlide && scene && (
          <SceneCanvas
            project={loadedProject}
            slide={currentSlide}
            local={scene.local}
            selectedPanelId={selectedPanelId}
            scrub={scrub}
            onSelectPanel={(panelId, clipId) => {
              setSelectedPanelId(panelId);
              setSelectedClipId(clipId);
            }}
            onDropMedia={(panelId, mediaId) => void addClips(panelId, [mediaId], null)}
          />
        )}
        {inspectorPanel && (
          <ClipInspector
            panel={inspectorPanel}
            clip={selected?.clip ?? null}
            sourceDuration={sourceDuration}
            defaultFit={loadedProject.default_fit}
            onUpdatePanel={updatePanel}
            onUpdateClip={(clipId, updates) => mutate("PATCH", `${base}/clips/${String(clipId)}`, updates, "Failed to update clip")}
            onSplit={splitSelected}
            onDeleteClip={(clipId) => void deleteClip(clipId)}
            onClose={() => {
              setSelectedClipId(null);
              setSelectedPanelId(null);
            }}
          />
        )}
      </div>
      <PaneSplitter
        paneRef={timelinePaneRef}
        height={timelineHeight}
        min={MIN_TIMELINE_HEIGHT}
        max={maxTimelineHeight}
        label="Resize timeline"
        onResize={resizeTimeline}
      />
      <div
        ref={timelinePaneRef}
        className={timelineHeight === null ? "editor-hotbar" : "editor-hotbar sized"}
        style={timelineHeight === null ? undefined : { height: timelineHeight }}
      >
        {selected && selectedVideo && sourceDuration !== null && (
          <TrimBar
            clip={selected.clip}
            sourceDuration={sourceDuration}
            onScrub={(time) => {
              const media = selected.clip.media;
              setScrub(
                time === null || !media
                  ? null
                  : { clipId: selected.clip.id, panelId: selected.panel.id, mediaId: media.id, ext: media.ext, time },
              );
            }}
            onCommit={(trim) => mutate("PATCH", `${base}/clips/${String(selected.clip.id)}`, trim, "Failed to trim clip")}
          />
        )}
        {selectedVideo && sourceDuration === null && <p className="trim-pending">Reading the video length…</p>}
        <Timeline
          project={loadedProject}
          playhead={Math.min(playhead, loadedProject.total_duration)}
          sceneIndex={safeSlideIndex}
          selectedClipId={selectedClipId}
          onSeek={(t) => {
            setPlayhead(t);
          }}
          onSelectClip={selectClip}
          onMoveClip={(clipId, panelId, position) =>
            mutate("POST", `${base}/clips/${String(clipId)}/move`, { panel_id: panelId, position }, "Failed to move clip")
          }
          onAddMedia={addClips}
          onAddScene={() =>
            mutate(
              "POST",
              `${base}/slides`,
              { layout_preset: "full", position: safeSlideIndex + 1 },
              "Failed to add scene",
              (updated) => {
                const added = updated.slides[safeSlideIndex + 1];
                if (added) setPlayhead(added.start);
                setSelectedClipId(null);
                setSelectedPanelId(added?.panels[0]?.id ?? null);
              },
            )
          }
          onDuplicateScene={(slideId) =>
            mutate("POST", `${base}/slides/${String(slideId)}/duplicate`, {}, "Failed to duplicate scene", (updated) => {
              setPlayhead(updated.slides[safeSlideIndex + 1]?.start ?? playhead);
            })
          }
          onDeleteScene={(slideId) =>
            mutate("DELETE", `${base}/slides/${String(slideId)}`, undefined, "Failed to delete scene", (updated) => {
              setSelectedClipId(null);
              setSelectedPanelId(null);
              setPlayhead(updated.slides[Math.max(0, safeSlideIndex - 1)]?.start ?? 0);
            })
          }
          onMoveScene={(slideId, toIndex) => {
            const ids = loadedProject.slides.map((s) => s.id).filter((id) => id !== slideId);
            ids.splice(toIndex, 0, slideId);
            return reorderSlides(ids, slideId);
          }}
          onSceneLength={updateSlideDuration}
          onSplit={splitSelected}
          onDeleteClip={() => {
            if (selectedClipId !== null) void deleteClip(selectedClipId);
          }}
        />
      </div>
    </>
  ) : (
    <>
      <div className="editor-workspace">
        {libraryOpen && (
          <LibraryDrawer
            mode="slides"
            onAdd={async (mediaIds) => {
              if (!currentSlide || mediaIds.length === 0) return false;
              return mutate("POST", `${base}/slides/${String(currentSlide.id)}/fill`, { media_ids: mediaIds }, "Failed to fill slide", () => {
                onToast(`Placed ${plural(mediaIds.length, "item")} in slide`);
              });
            }}
            onPreviewMedia={setPreviewMediaId}
          />
        )}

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
            onRemoveFromTray={(trayId) => mutate("DELETE", `${base}/tray/${String(trayId)}`, undefined, "Failed to remove item from tray")}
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
        onAddSlide={() =>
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
          )
        }
        onDuplicateSlide={(slideId) =>
          mutate("POST", `${base}/slides/${String(slideId)}/duplicate`, {}, "Failed to duplicate slide", () => {
            setActiveSlideIndex(safeSlideIndex + 1);
            setSelectedPanelId(null);
            onToast("Duplicated slide");
          })
        }
        onDeleteSlide={async (slideId) => {
          if (loadedProject.slides.length <= 1) {
            onToast("Projects must have at least one slide");
            return false;
          }
          return mutate("DELETE", `${base}/slides/${String(slideId)}`, undefined, "Failed to delete slide", () => {
            setActiveSlideIndex(Math.max(0, safeSlideIndex - 1));
            setSelectedPanelId(null);
            onToast("Deleted slide");
          });
        }}
        onReorderSlides={reorderSlides}
        onUpdateDuration={(duration) => (currentSlide ? updateSlideDuration(currentSlide.id, duration) : Promise.resolve(false))}
      />
    </>
  );

  return (
    <div className={isVideo ? "project-editor video" : "project-editor"}>
      {header}
      {body}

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

      {renameOpen && (
        <Modal
          title="Rename Project"
          onClose={() => {
            setRenameOpen(false);
          }}
          onSubmit={(e) => {
            void applyRename(e);
          }}
          footer={
            <>
              <button
                type="button"
                disabled={metaBusy}
                onClick={() => {
                  setRenameOpen(false);
                }}
              >
                Cancel
              </button>
              <button type="submit" className="primary" disabled={metaBusy || !renameVal.trim()}>
                Save
              </button>
            </>
          }
        >
          <div className="field">
            <label htmlFor={renameInputId}>Project Name</label>
            <input
              id={renameInputId}
              type="text"
              value={renameVal}
              onChange={(e) => {
                setRenameVal(e.target.value);
              }}
              autoFocus
            />
          </div>
        </Modal>
      )}

      {deleteOpen && (
        <ConfirmModal
          title="Delete project?"
          message={`Delete "${loadedProject.name}"? Media files in your library are not affected.`}
          confirmLabel="Delete"
          danger
          onConfirm={() => {
            void confirmDelete();
          }}
          onClose={() => {
            setDeleteOpen(false);
          }}
        />
      )}

      {settingsOpen && (
        <ProjectSettingsModal
          project={loadedProject}
          onSave={(updates) =>
            mutate("PATCH", base, updates, "Failed to save settings", (updated) => {
              if (updates.name !== loadedProject.name) onRenamed?.(updated.name);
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
      {playing &&
        (isVideo ? (
          <TimelinePlayer
            project={loadedProject}
            startAt={Math.min(playhead, loadedProject.total_duration)}
            onClose={() => {
              setPlaying(false);
            }}
          />
        ) : (
          <ProjectPlayer
            project={loadedProject}
            initialSlideIndex={safeSlideIndex}
            onClose={() => {
              setPlaying(false);
            }}
          />
        ))}
    </div>
  );
}
