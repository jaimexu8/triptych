import { useId, useState } from "react";
import { FramingControls } from "./FramingControls";
import { formatTimecode, parseTimecode } from "./timecode";
import type { ProjectClip, ProjectPanel } from "./types";

interface Props {
  panel: ProjectPanel;
  clip: ProjectClip | null;
  sourceDuration: number | null;
  defaultFit: "cover" | "contain";
  onUpdatePanel: (panelId: number, updates: Record<string, unknown>) => Promise<boolean>;
  onUpdateClip: (clipId: number, updates: Record<string, unknown>) => Promise<boolean>;
  onSplit: () => void;
  onDeleteClip: (clipId: number) => void;
  onClose: () => void;
}

type Field = "in_point" | "out_point" | "duration";

export function ClipInspector({ panel, clip, sourceDuration, defaultFit, onUpdatePanel, onUpdateClip, onSplit, onDeleteClip, onClose }: Props) {
  const [draft, setDraft] = useState<{ clipId: number; field: Field; value: string } | null>(null);
  const ids = { in: useId(), out: useId(), dur: useId(), mute: useId() };
  const media = clip?.media ?? null;
  const isVideo = media?.type === "video";

  const shown = (field: Field, value: number) =>
    clip && draft?.clipId === clip.id && draft.field === field ? draft.value : formatTimecode(value, 2);

  const commit = (field: Field, raw: string) => {
    setDraft(null);
    if (!clip) return;
    const value = parseTimecode(raw);
    if (value === null) return;
    if (field === "duration" && value < 0.1) return;
    void onUpdateClip(clip.id, { [field]: value });
  };

  const timeInput = (field: Field, id: string, label: string, value: number) => (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        inputMode="decimal"
        value={shown(field, value)}
        onChange={(e) => {
          if (clip) setDraft({ clipId: clip.id, field, value: e.target.value });
        }}
        onBlur={(e) => {
          commit(field, e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          else if (e.key === "Escape") {
            setDraft(null);
            e.currentTarget.blur();
          }
        }}
      />
    </div>
  );

  return (
    <aside className="panel-inspector" aria-label="Clip inspector">
      <div className="inspector-head">
        <h3>{clip ? (isVideo ? "Video clip" : "Image") : `Track ${String(panel.panel_index + 1)}`}</h3>
        <button type="button" className="ghost" aria-label="Close inspector" onClick={onClose}>
          ×
        </button>
      </div>

      {clip && (
        <>
          <div className="inspector-media-name" title={media?.name}>
            {media?.name ?? "Source deleted"}
          </div>
          <div className="inspector-section">
            <span className="field-group-title">Timing (minutes:seconds)</span>
            {isVideo && sourceDuration !== null ? (
              <div className="field-grid">
                {timeInput("in_point", ids.in, "Start", clip.in_point)}
                {timeInput("out_point", ids.out, "End", clip.out_point ?? sourceDuration)}
              </div>
            ) : isVideo ? (
              <p className="muted">Reading the video length…</p>
            ) : (
              timeInput("duration", ids.dur, "Show for", clip.duration)
            )}
            <div className="muted">
              Plays {formatTimecode(clip.start, 1)}–{formatTimecode(clip.start + clip.duration, 1)} in this scene
            </div>
            {isVideo && (
              <label htmlFor={ids.mute} className="field-inline">
                <input
                  id={ids.mute}
                  type="checkbox"
                  checked={clip.muted}
                  onChange={(e) => void onUpdateClip(clip.id, { muted: e.target.checked })}
                />
                Mute this clip
              </label>
            )}
            <div className="inspector-actions">
              <button type="button" title="Split at the playhead (S)" onClick={onSplit}>
                Split at playhead
              </button>
              <button type="button" className="danger" onClick={() => { onDeleteClip(clip.id); }}>
                Remove
              </button>
            </div>
          </div>
        </>
      )}

      <div className="inspector-section">
        <span className="field-group-title">Track {panel.panel_index + 1} framing</span>
        <FramingControls panel={panel} media={media} defaultFit={defaultFit} onUpdatePanel={onUpdatePanel} />
      </div>
    </aside>
  );
}
