import { ArrowLeft, Play, Redo2, Undo2 } from "lucide-react";
import { LAYOUT_PRESET_OPTIONS } from "./projectGeometry";
import type { Project, ProjectSlide } from "./types";

interface Props {
  project: Project;
  currentSlide: ProjectSlide | undefined;
  libraryOpen: boolean;
  hasEmptyPanels: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onBack: () => void;
  onToggleLibrary: () => void;
  onSelectPreset: (presetId: string) => void;
  onOpenCustomLayout: () => void;
  onOpenAutoPlace: () => void;
  onReshuffle: () => void;
  onAutoFillEmpty: () => void;
  onOpenSettings: () => void;
  onOpenExport: () => void;
  onPlay: () => void;
  onRename: () => void;
  onDelete: () => void;
}

const MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = MAC ? "⌘" : "Ctrl+";

export function EditorHeader({
  project,
  currentSlide,
  libraryOpen,
  hasEmptyPanels,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  onBack,
  onToggleLibrary,
  onSelectPreset,
  onOpenCustomLayout,
  onOpenAutoPlace,
  onReshuffle,
  onAutoFillEmpty,
  onOpenSettings,
  onOpenExport,
  onPlay,
  onRename,
  onDelete,
}: Props) {
  const isVideo = project.kind === "video";
  return (
    <header className="editor-header">
      <div className="editor-header-left">
        <button type="button" className="ghost" onClick={onBack}>
          <ArrowLeft size={16} strokeWidth={1.5} aria-hidden="true" />
          <span>Projects</span>
        </button>
        <span className="editor-divider" aria-hidden="true" />
        <button
          type="button"
          className="editor-title"
          title="Rename project"
          aria-label={`Rename project ${project.name}`}
          onClick={onRename}
        >
          {project.name}
        </button>
        <span className="editor-dims">
          {isVideo ? "Video" : "Slides"} · {project.width} × {project.height}
        </span>
        <button type="button" aria-pressed={libraryOpen} onClick={onToggleLibrary}>
          Library
        </button>
        <div className="editor-history" role="group" aria-label="History">
          <button
            type="button"
            className="ghost icon-btn"
            aria-label="Undo"
            title={`Undo (${MOD}Z)`}
            disabled={!canUndo}
            onClick={onUndo}
          >
            <Undo2 size={16} strokeWidth={1.5} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="ghost icon-btn"
            aria-label="Redo"
            title={`Redo (${MOD}Shift+Z)`}
            disabled={!canRedo}
            onClick={onRedo}
          >
            <Redo2 size={16} strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="editor-header-right">
        <div className="editor-preset-group" role="group" aria-label={isVideo ? "Scene layout" : "Slide layout"}>
          {LAYOUT_PRESET_OPTIONS.map((pr) => (
            <button
              key={pr.id}
              type="button"
              aria-pressed={currentSlide?.layout_preset === pr.id && !currentSlide.custom_layout}
              onClick={() => {
                onSelectPreset(pr.id);
              }}
            >
              {pr.label}
            </button>
          ))}
          <button
            type="button"
            aria-pressed={Boolean(currentSlide?.custom_layout)}
            onClick={onOpenCustomLayout}
          >
            Custom
          </button>
        </div>

        {!isVideo && (
          <button
            type="button"
            className="btn-autoplace"
            title="Auto-place images using panel rules"
            onClick={onOpenAutoPlace}
          >
            Auto-place
          </button>
        )}

        {!isVideo && (
          <button
            type="button"
            className="btn-reshuffle"
            title="Reshuffle unlocked panels with new random matches"
            onClick={onReshuffle}
          >
            Reshuffle
          </button>
        )}

        {!isVideo && hasEmptyPanels && (
          <button
            type="button"
            className="btn-autofill-empty btn-warning"
            title="Auto-fill all empty or deleted panels across project"
            onClick={onAutoFillEmpty}
          >
            Auto-fill empty
          </button>
        )}

        <button type="button" onClick={onOpenSettings}>
          Settings
        </button>

        <button
          type="button"
          className="danger"
          title="Delete project"
          aria-label={`Delete project ${project.name}`}
          onClick={onDelete}
        >
          Delete
        </button>

        <button
          type="button"
          className="btn-export"
          title={isVideo ? "Export the video" : "Export project as image, PDF, or video"}
          onClick={onOpenExport}
        >
          Export
        </button>

        <button type="button" className="primary btn-play" onClick={onPlay}>
          <Play size={14} strokeWidth={1.75} fill="currentColor" aria-hidden="true" />
          <span>Play</span>
        </button>
      </div>
    </header>
  );
}
