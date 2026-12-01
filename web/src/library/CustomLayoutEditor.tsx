import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { getJson, send } from "../api";
import { Modal } from "./Modal";
import {
  findLayoutDividers,
  moveLayoutDivider,
  removePanelRect,
  splitPanelRect,
  type LayoutDivider,
} from "./projectGeometry";
import type { CustomLayout, ProjectPanelGeometry } from "./types";

interface Props {
  canvasWidth: number;
  canvasHeight: number;
  initialPanels: readonly ProjectPanelGeometry[];
  onApply: (panels: ProjectPanelGeometry[]) => Promise<boolean>;
  onToast: (message: string) => void;
  onClose: () => void;
}

export function CustomLayoutEditor({
  canvasWidth,
  canvasHeight,
  initialPanels,
  onApply,
  onToast,
  onClose,
}: Props) {
  const [panels, setPanels] = useState<ProjectPanelGeometry[]>(() =>
    initialPanels.length > 0 ? initialPanels.map((p) => ({ ...p })) : [{ x: 0, y: 0, w: 1, h: 1 }],
  );
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [savedLayouts, setSavedLayouts] = useState<CustomLayout[]>([]);
  const [layoutName, setLayoutName] = useState("");
  const [saving, setSaving] = useState(false);
  const [applying, setApplying] = useState(false);
  const [draggingDividerId, setDraggingDividerId] = useState<string | null>(null);
  const activeDividerRef = useRef<LayoutDivider | null>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const saveNameId = useId();

  useEffect(() => {
    let cancelled = false;
    getJson<CustomLayout[]>("/api/projects/layouts/custom")
      .then((list) => {
        if (!cancelled) setSavedLayouts(list);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const dividers = useMemo(() => findLayoutDividers(panels), [panels]);

  const safeSelected = Math.min(selectedIndex, Math.max(0, panels.length - 1));

  const split = (axis: "horizontal" | "vertical") => {
    setPanels((prev) => splitPanelRect(prev, safeSelected, axis));
  };

  const removeSelected = () => {
    const next = removePanelRect(panels, safeSelected);
    if (next.length < panels.length) {
      setPanels(next);
      setSelectedIndex(Math.max(0, safeSelected - 1));
    }
  };

  const reset = () => {
    setPanels([{ x: 0, y: 0, w: 1, h: 1 }]);
    setSelectedIndex(0);
  };

  const handleDividerDown = (e: PointerEvent<HTMLDivElement>, divider: LayoutDivider) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    activeDividerRef.current = divider;
    setDraggingDividerId(divider.id);
  };

  const handleDividerMove = (e: PointerEvent<HTMLDivElement>) => {
    const divider = activeDividerRef.current;
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!divider || !rect || rect.width <= 0 || rect.height <= 0) return;

    const rawPos =
      divider.orientation === "vertical"
        ? (e.clientX - rect.left) / rect.width
        : (e.clientY - rect.top) / rect.height;

    setPanels((prev) => moveLayoutDivider(prev, divider, rawPos));
  };

  const handleDividerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    activeDividerRef.current = null;
    setDraggingDividerId(null);
  };

  const saveLayout = async () => {
    if (!layoutName.trim() || saving) return;
    setSaving(true);
    try {
      const saved = await send<CustomLayout>("POST", "/api/projects/layouts/custom", {
        name: layoutName.trim(),
        panels,
      });
      setSavedLayouts((prev) => [saved, ...prev]);
      setLayoutName("");
      onToast(`Saved layout "${saved.name}"`);
    } catch {
      onToast("Failed to save custom layout");
    } finally {
      setSaving(false);
    }
  };

  const apply = async () => {
    setApplying(true);
    try {
      const ok = await onApply(panels);
      if (ok) onClose();
    } finally {
      setApplying(false);
    }
  };

  const canRemove = useMemo(() => removePanelRect(panels, safeSelected).length < panels.length, [panels, safeSelected]);

  return (
    <Modal
      wide
      title="Custom Layout"
      onClose={onClose}
      footer={
        <>
          <button type="button" disabled={applying} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="primary"
            disabled={applying}
            onClick={() => {
              void apply();
            }}
          >
            {applying ? "Applying…" : "Apply layout"}
          </button>
        </>
      }
    >
      <div className="custom-layout-toolbar">
        <button
          type="button"
          onClick={() => {
            split("horizontal");
          }}
        >
          Split horizontally
        </button>
        <button
          type="button"
          onClick={() => {
            split("vertical");
          }}
        >
          Split vertically
        </button>
        <button type="button" disabled={!canRemove} onClick={removeSelected}>
          Remove panel
        </button>
        <button type="button" onClick={reset}>
          Reset
        </button>
        <span className="muted">{panels.length} panel{panels.length === 1 ? "" : "s"} · Drag dividers to resize</span>
      </div>

      <div className="custom-layout-stage">
        <div
          ref={canvasRef}
          className="custom-layout-canvas"
          style={
            {
              "--canvas-w": canvasWidth,
              "--canvas-h": canvasHeight,
            } as CSSProperties
          }
        >
          {panels.map((p, idx) => (
            <button
              key={idx}
              type="button"
              className="custom-layout-panel"
              aria-pressed={idx === safeSelected}
              aria-label={`Custom layout panel ${String(idx + 1)}`}
              style={{
                left: `${String(p.x * 100)}%`,
                top: `${String(p.y * 100)}%`,
                width: `${String(p.w * 100)}%`,
                height: `${String(p.h * 100)}%`,
              }}
              onClick={() => {
                setSelectedIndex(idx);
              }}
            >
              {idx + 1}
            </button>
          ))}

          {dividers.map((div) => (
            <div
              key={div.id}
              className={[
                "custom-layout-divider",
                div.orientation,
                draggingDividerId === div.id ? "dragging" : "",
              ]
                .filter(Boolean)
                .join(" ")}
              style={
                div.orientation === "vertical"
                  ? {
                      left: `${String(div.pos * 100)}%`,
                      top: `${String(div.start * 100)}%`,
                      height: `${String((div.end - div.start) * 100)}%`,
                    }
                  : {
                      top: `${String(div.pos * 100)}%`,
                      left: `${String(div.start * 100)}%`,
                      width: `${String((div.end - div.start) * 100)}%`,
                    }
              }
              onPointerDown={(e) => {
                handleDividerDown(e, div);
              }}
              onPointerMove={handleDividerMove}
              onPointerUp={handleDividerUp}
              onPointerCancel={handleDividerUp}
            />
          ))}
        </div>
      </div>

      <div className="field">
        <label htmlFor={saveNameId}>Save for reuse across projects</label>
        <div className="custom-layout-save-row">
          <input
            id={saveNameId}
            type="text"
            placeholder="Layout name (e.g. Hero + 3)"
            value={layoutName}
            onChange={(e) => {
              setLayoutName(e.target.value);
            }}
          />
          <button
            type="button"
            disabled={!layoutName.trim() || saving}
            onClick={() => {
              void saveLayout();
            }}
          >
            {saving ? "Saving…" : "Save layout"}
          </button>
        </div>
      </div>

      {savedLayouts.length > 0 && (
        <div className="field-group">
          <span className="field-group-title">Saved custom layouts</span>
          <div className="custom-layout-saved">
            {savedLayouts.map((layout) => (
              <button
                key={layout.id}
                type="button"
                onClick={() => {
                  setPanels(layout.panels.map((p) => ({ ...p })));
                  setSelectedIndex(0);
                }}
              >
                {layout.name} ({layout.panels.length})
              </button>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}
