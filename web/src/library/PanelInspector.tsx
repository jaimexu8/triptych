import { useId, useState } from "react";
import { FocalPad } from "./FocalPad";
import { formatTimecode, parseTimecode } from "./timecode";
import type { ProjectPanel } from "./types";

interface Props {
  panel: ProjectPanel;
  defaultFit: "cover" | "contain";
  onUpdatePanel: (panelId: number, updates: Record<string, unknown>) => Promise<boolean>;
  onSwapPanel: (panelId: number) => Promise<void>;
  onAutoFillPanel: (panelId: number) => Promise<void>;
  onEditPanelRule: (panel: ProjectPanel) => void;
  onClose: () => void;
}

export function PanelInspector({
  panel,
  defaultFit,
  onUpdatePanel,
  onSwapPanel,
  onAutoFillPanel,
  onEditPanelRule,
  onClose,
}: Props) {
  const [inDraft, setInDraft] = useState<{ panelId: number; value: string } | null>(null);
  const [outDraft, setOutDraft] = useState<{ panelId: number; value: string } | null>(null);

  const fitId = useId();
  const inId = useId();
  const outId = useId();
  const endBehaviorId = useId();
  const unmutedId = useId();
  const lockedId = useId();

  const inValue = inDraft?.panelId === panel.id ? inDraft.value : (panel.in_point !== null ? formatTimecode(panel.in_point, 2) : "");
  const outValue = outDraft?.panelId === panel.id ? outDraft.value : (panel.out_point !== null ? formatTimecode(panel.out_point, 2) : "");

  const commitTimePoint = (field: "in_point" | "out_point", raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed) {
      void onUpdatePanel(panel.id, { [field]: null });
      return;
    }
    const num = parseTimecode(trimmed);
    if (num !== null) {
      void onUpdatePanel(panel.id, { [field]: num });
    }
  };

  return (
    <aside className="panel-inspector" aria-label="Panel inspector">
      <div className="inspector-head">
        <h3>Panel {panel.panel_index + 1}</h3>
        <button type="button" className="ghost" aria-label="Close inspector" onClick={onClose}>
          ×
        </button>
      </div>

      <div className="inspector-media-name" title={panel.media?.name}>
        {panel.media ? panel.media.name : panel.source_deleted ? "Source deleted" : "Empty panel"}
      </div>

      <div className="inspector-section">
        <div className="field">
          <label htmlFor={fitId}>Fit</label>
          <select
            id={fitId}
            value={panel.fit ?? ""}
            onChange={(e) => {
              const v = e.target.value;
              void onUpdatePanel(panel.id, { fit: v === "" ? null : v });
            }}
          >
            <option value="">Project default ({defaultFit})</option>
            <option value="cover">Cover (crop to fill)</option>
            <option value="contain">Contain (letterbox)</option>
          </select>
        </div>
      </div>

      {panel.media && (
        <div className="inspector-section">
          <span className="field-group-title">Focal point</span>
          <FocalPad
            imageSrc={
              panel.media.type === "video"
                ? `/api/media/${String(panel.media.id)}/thumb`
                : `/api/media/${String(panel.media.id)}/file`
            }
            focalX={panel.focal_x}
            focalY={panel.focal_y}
            onChange={(focal) => void onUpdatePanel(panel.id, focal)}
          />
        </div>
      )}

      {panel.media?.type === "video" && (
        <div className="inspector-section">
          <span className="field-group-title">Video</span>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={inId}>In point (m:ss)</label>
              <input
                id={inId}
                type="text"
                inputMode="decimal"
                placeholder="0:00"
                value={inValue}
                onChange={(e) => {
                  setInDraft({ panelId: panel.id, value: e.target.value });
                }}
                onBlur={() => {
                  commitTimePoint("in_point", inValue);
                  setInDraft(null);
                }}
              />
            </div>
            <div className="field">
              <label htmlFor={outId}>Out point (m:ss)</label>
              <input
                id={outId}
                type="text"
                inputMode="decimal"
                placeholder={panel.media.duration !== null ? formatTimecode(panel.media.duration) : "End"}
                value={outValue}
                onChange={(e) => {
                  setOutDraft({ panelId: panel.id, value: e.target.value });
                }}
                onBlur={() => {
                  commitTimePoint("out_point", outValue);
                  setOutDraft(null);
                }}
              />
            </div>
          </div>

          <div className="field">
            <label htmlFor={endBehaviorId}>When shorter than slide</label>
            <select
              id={endBehaviorId}
              value={panel.loop ? "loop" : "freeze"}
              onChange={(e) => {
                void onUpdatePanel(panel.id, { loop: e.target.value === "loop" });
              }}
            >
              <option value="loop">Loop</option>
              <option value="freeze">Freeze on last frame</option>
            </select>
          </div>

          <label htmlFor={unmutedId} className="field-inline">
            <input
              id={unmutedId}
              type="checkbox"
              checked={panel.unmuted}
              onChange={(e) => {
                void onUpdatePanel(panel.id, { unmuted: e.target.checked });
              }}
            />
            Unmute alongside primary video
          </label>
        </div>
      )}

      <div className="inspector-section">
        <span className="field-group-title">Placement</span>
        <label htmlFor={lockedId} className="field-inline">
          <input
            id={lockedId}
            type="checkbox"
            checked={panel.locked}
            onChange={(e) => {
              void onUpdatePanel(panel.id, { locked: e.target.checked });
            }}
          />
          Lock panel
        </label>

        {panel.rule && <div className="muted">Rule: {panel.rule}</div>}

        <div className="inspector-actions">
          <button
            type="button"
            onClick={() => {
              onEditPanelRule(panel);
            }}
          >
            Edit rule
          </button>
          {panel.media ? (
            <>
              <button
                type="button"
                onClick={() => {
                  void onSwapPanel(panel.id);
                }}
              >
                Swap
              </button>
              <button
                type="button"
                className="danger"
                onClick={() => {
                  void onUpdatePanel(panel.id, { clear_media: true });
                }}
              >
                Clear
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => {
                void onAutoFillPanel(panel.id);
              }}
            >
              Auto-fill
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
