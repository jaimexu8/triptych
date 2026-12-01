import { LAYOUT_PRESET_OPTIONS } from "./projectGeometry";
import type { Project, ProjectSlide } from "./types";

interface Props {
  project: Project;
  currentSlide: ProjectSlide | undefined;
  libraryOpen: boolean;
  hasEmptyPanels: boolean;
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
}

export function EditorHeader({
  project,
  currentSlide,
  libraryOpen,
  hasEmptyPanels,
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
}: Props) {
  return (
    <header className="editor-header">
      <div className="editor-header-left">
        <button type="button" className="ghost" onClick={onBack}>
          ← Projects
        </button>
        <span className="editor-divider" aria-hidden="true">
          |
        </span>
        <span className="editor-title">{project.name}</span>
        <span className="editor-dims">
          {project.width} × {project.height}
        </span>
        <button type="button" aria-pressed={libraryOpen} onClick={onToggleLibrary}>
          Library
        </button>
      </div>

      <div className="editor-header-right">
        <div className="editor-preset-group" role="group" aria-label="Slide layout">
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

        <button
          type="button"
          className="btn-autoplace"
          title="Auto-place media using panel rules"
          onClick={onOpenAutoPlace}
        >
          Auto-place
        </button>

        <button
          type="button"
          className="btn-reshuffle"
          title="Reshuffle unlocked panels with new random matches"
          onClick={onReshuffle}
        >
          Reshuffle
        </button>

        {hasEmptyPanels && (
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
          className="btn-export"
          title="Export project as image, PDF, or video"
          onClick={onOpenExport}
        >
          Export
        </button>

        <button type="button" className="primary btn-play" onClick={onPlay}>
          Play
        </button>
      </div>
    </header>
  );
}
