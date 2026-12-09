import { useId, useState, type SyntheticEvent } from "react";
import { Modal } from "./Modal";
import { CANVAS_PRESETS } from "./projectGeometry";
import { formatTimecode, parseTimecode } from "./timecode";
import type { Project } from "./types";

interface Props {
  project: Project;
  onSave: (updates: {
    name: string;
    width: number;
    height: number;
    bg_color: string;
    gap: number;
    margin: number;
    default_fit: "cover" | "contain";
    default_image_duration: number;
    crossfade: number;
  }) => Promise<boolean>;
  onClose: () => void;
}

function matchingPresetId(width: number, height: number): string {
  const found = CANVAS_PRESETS.find((p) => p.width === width && p.height === height);
  return found ? found.id : "custom";
}

export function ProjectSettingsModal({ project, onSave, onClose }: Props) {
  const [name, setName] = useState(project.name);
  const [presetId, setPresetId] = useState(() => matchingPresetId(project.width, project.height));
  const [width, setWidth] = useState(project.width);
  const [height, setHeight] = useState(project.height);
  const [bgColor, setBgColor] = useState(project.bg_color);
  const [gap, setGap] = useState(project.gap);
  const [margin, setMargin] = useState(project.margin);
  const [defaultFit, setDefaultFit] = useState<"cover" | "contain">(project.default_fit);
  const [defaultDurText, setDefaultDurText] = useState(formatTimecode(project.default_image_duration));
  const defaultDur = parseTimecode(defaultDurText);
  const [crossfade, setCrossfade] = useState(project.crossfade);
  const [busy, setBusy] = useState(false);

  const idPrefix = useId();

  const handlePresetChange = (nextId: string) => {
    setPresetId(nextId);
    const preset = CANVAS_PRESETS.find((p) => p.id === nextId);
    if (preset) {
      setWidth(preset.width);
      setHeight(preset.height);
    }
  };

  const submit = async (e: SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      const ok = await onSave({
        name: name.trim(),
        width: Math.max(320, Math.min(7680, Math.round(width) || project.width)),
        height: Math.max(320, Math.min(7680, Math.round(height) || project.height)),
        bg_color: bgColor,
        gap: Number.isFinite(gap) ? Math.max(0, Math.min(64, Math.round(gap))) : project.gap,
        margin: Number.isFinite(margin) ? Math.max(0, Math.min(128, Math.round(margin))) : project.margin,
        default_fit: defaultFit,
        default_image_duration: defaultDur !== null ? Math.max(0.5, Math.min(3600, defaultDur)) : project.default_image_duration,
        crossfade: Number.isFinite(crossfade) ? Math.max(0, Math.min(1, crossfade)) : project.crossfade,
      });
      if (ok) onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Project Settings"
      onClose={onClose}
      onSubmit={(e) => {
        void submit(e);
      }}
      footer={
        <>
          <button type="button" disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={busy || !name.trim() || defaultDur === null}>
            Save Settings
          </button>
        </>
      }
    >
      <div className="field">
        <label htmlFor={`${idPrefix}-name`}>Name</label>
        <input
          id={`${idPrefix}-name`}
          type="text"
          value={name}
          onChange={(e) => {
            setName(e.target.value);
          }}
          autoFocus
        />
      </div>

      <div className="field">
        <label htmlFor={`${idPrefix}-canvas`}>Canvas Size</label>
        <select
          id={`${idPrefix}-canvas`}
          value={presetId}
          onChange={(e) => {
            handlePresetChange(e.target.value);
          }}
        >
          {CANVAS_PRESETS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
          <option value="custom">Custom size…</option>
        </select>
      </div>

      {presetId === "custom" && (
        <div className="field-grid">
          <div className="field">
            <label htmlFor={`${idPrefix}-w`}>Width (px)</label>
            <input
              id={`${idPrefix}-w`}
              type="number"
              min={320}
              max={7680}
              value={width}
              onChange={(e) => {
                setWidth(Number(e.target.value));
              }}
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-h`}>Height (px)</label>
            <input
              id={`${idPrefix}-h`}
              type="number"
              min={320}
              max={7680}
              value={height}
              onChange={(e) => {
                setHeight(Number(e.target.value));
              }}
            />
          </div>
        </div>
      )}

      <div className="field-grid">
        <div className="field">
          <label htmlFor={`${idPrefix}-bg`}>Background Color</label>
          <input
            id={`${idPrefix}-bg`}
            type="color"
            value={bgColor}
            onChange={(e) => {
              setBgColor(e.target.value);
            }}
          />
        </div>
        <div className="field">
          <label htmlFor={`${idPrefix}-fit`}>Default Panel Fit</label>
          <select
            id={`${idPrefix}-fit`}
            value={defaultFit}
            onChange={(e) => {
              setDefaultFit(e.target.value as "cover" | "contain");
            }}
          >
            <option value="cover">Cover (crop to fill)</option>
            <option value="contain">Contain (letterbox)</option>
          </select>
        </div>
      </div>

      <div className="field-grid">
        <div className="field">
          <label htmlFor={`${idPrefix}-gap`}>Panel Gap (px)</label>
          <input
            id={`${idPrefix}-gap`}
            type="number"
            min={0}
            max={64}
            value={gap}
            onChange={(e) => {
              setGap(Number(e.target.value));
            }}
          />
        </div>
        <div className="field">
          <label htmlFor={`${idPrefix}-margin`}>Outer Margin (px)</label>
          <input
            id={`${idPrefix}-margin`}
            type="number"
            min={0}
            max={128}
            value={margin}
            onChange={(e) => {
              setMargin(Number(e.target.value));
            }}
          />
        </div>
      </div>

      <div className="field-grid">
        <div className="field">
          <label htmlFor={`${idPrefix}-dur`}>Image Duration (m:ss)</label>
          <input
            id={`${idPrefix}-dur`}
            type="text"
            inputMode="decimal"
            placeholder="0:05"
            aria-invalid={defaultDur === null}
            value={defaultDurText}
            onChange={(e) => {
              setDefaultDurText(e.target.value);
            }}
          />
        </div>
        <div className="field">
          <label htmlFor={`${idPrefix}-xfade`}>
            Crossfade between {project.kind === "video" ? "scenes" : "slides"} (0–1 s)
          </label>
          <input
            id={`${idPrefix}-xfade`}
            type="number"
            min={0}
            max={1}
            step={0.1}
            value={crossfade}
            onChange={(e) => {
              setCrossfade(Number(e.target.value));
            }}
          />
        </div>
      </div>
    </Modal>
  );
}
