import { useId, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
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

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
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
  const [dragFocal, setDragFocal] = useState<{ panelId: number; x: number; y: number } | null>(null);
  const [inDraft, setInDraft] = useState<{ panelId: number; value: string } | null>(null);
  const [outDraft, setOutDraft] = useState<{ panelId: number; value: string } | null>(null);
  const padRef = useRef<HTMLDivElement>(null);

  const fitId = useId();
  const inId = useId();
  const outId = useId();
  const endBehaviorId = useId();
  const unmutedId = useId();
  const lockedId = useId();

  const focalX = dragFocal?.panelId === panel.id ? dragFocal.x : panel.focal_x;
  const focalY = dragFocal?.panelId === panel.id ? dragFocal.y : panel.focal_y;
  const inValue = inDraft?.panelId === panel.id ? inDraft.value : (panel.in_point !== null ? String(panel.in_point) : "");
  const outValue = outDraft?.panelId === panel.id ? outDraft.value : (panel.out_point !== null ? String(panel.out_point) : "");

  const pointFromEvent = (e: PointerEvent<HTMLDivElement>): { x: number; y: number } | null => {
    const rect = padRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: Number(clamp01((e.clientX - rect.left) / rect.width).toFixed(3)),
      y: Number(clamp01((e.clientY - rect.top) / rect.height).toFixed(3)),
    };
  };

  const handlePadDown = (e: PointerEvent<HTMLDivElement>) => {
    const pt = pointFromEvent(e);
    if (!pt) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragFocal({ panelId: panel.id, x: pt.x, y: pt.y });
  };

  const handlePadMove = (e: PointerEvent<HTMLDivElement>) => {
    if (dragFocal?.panelId !== panel.id) return;
    const pt = pointFromEvent(e);
    if (!pt) return;
    setDragFocal({ panelId: panel.id, x: pt.x, y: pt.y });
  };

  const handlePadUp = (e: PointerEvent<HTMLDivElement>) => {
    if (dragFocal?.panelId !== panel.id) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    const pt = pointFromEvent(e) ?? { x: dragFocal.x, y: dragFocal.y };
    setDragFocal(null);
    void onUpdatePanel(panel.id, { focal_x: pt.x, focal_y: pt.y });
  };

  const handlePadKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 0.1 : 0.05;
    let nx = panel.focal_x;
    let ny = panel.focal_y;
    if (e.key === "ArrowLeft") nx = clamp01(nx - step);
    else if (e.key === "ArrowRight") nx = clamp01(nx + step);
    else if (e.key === "ArrowUp") ny = clamp01(ny - step);
    else if (e.key === "ArrowDown") ny = clamp01(ny + step);
    else return;
    e.preventDefault();
    void onUpdatePanel(panel.id, { focal_x: Number(nx.toFixed(3)), focal_y: Number(ny.toFixed(3)) });
  };

  const commitTimePoint = (field: "in_point" | "out_point", raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed) {
      void onUpdatePanel(panel.id, { [field]: null });
      return;
    }
    const num = Number(trimmed);
    if (Number.isFinite(num) && num >= 0) {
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
          <div
            ref={padRef}
            className="focal-pad"
            tabIndex={0}
            role="application"
            aria-label={`Focal point (${String(Math.round(focalX * 100))}%, ${String(Math.round(focalY * 100))}%)`}
            onPointerDown={handlePadDown}
            onPointerMove={handlePadMove}
            onPointerUp={handlePadUp}
            onPointerCancel={() => {
              setDragFocal(null);
            }}
            onKeyDown={handlePadKey}
          >
            <img
              src={
                panel.media.type === "video"
                  ? `/api/media/${String(panel.media.id)}/thumb`
                  : `/api/media/${String(panel.media.id)}/file`
              }
              alt=""
            />
            <div
              className="focal-marker"
              style={{ left: `${String(focalX * 100)}%`, top: `${String(focalY * 100)}%` }}
            />
          </div>
          <div className="focal-meta">
            <span>
              {Math.round(focalX * 100)}% × {Math.round(focalY * 100)}%
            </span>
            <button
              type="button"
              onClick={() => {
                void onUpdatePanel(panel.id, { focal_x: 0.5, focal_y: 0.5 });
              }}
            >
              Center
            </button>
          </div>
        </div>
      )}

      {panel.media?.type === "video" && (
        <div className="inspector-section">
          <span className="field-group-title">Video</span>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={inId}>In point (s)</label>
              <input
                id={inId}
                type="number"
                min={0}
                step={0.1}
                placeholder="0"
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
              <label htmlFor={outId}>Out point (s)</label>
              <input
                id={outId}
                type="number"
                min={0}
                step={0.1}
                placeholder={panel.media.duration !== null ? panel.media.duration.toFixed(1) : "End"}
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
