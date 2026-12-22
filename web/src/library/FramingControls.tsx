import { FlipHorizontal2, FlipVertical2, RotateCcwSquare, RotateCwSquare } from "lucide-react";
import { useId, useState } from "react";
import { FocalPad } from "./FocalPad";
import { flipHorizontal, flipVertical, MAX_ZOOM, MIN_ZOOM, rotateClockwise, rotateCounterClockwise, type Orientation } from "./panelFraming";
import type { ProjectPanel, ProjectPanelMedia } from "./types";

interface Props {
  panel: ProjectPanel;
  media: ProjectPanelMedia | null;
  defaultFit: "cover" | "contain";
  onUpdatePanel: (panelId: number, updates: Record<string, unknown>) => Promise<boolean>;
}

export function FramingControls({ panel, media, defaultFit, onUpdatePanel }: Props) {
  const fitId = useId();
  const zoomId = useId();
  const [zoomDraft, setZoomDraft] = useState<{ panelId: number; value: number } | null>(null);
  const orientation: Orientation = { rotation: panel.rotation, mirror: panel.mirror };
  const zoom = zoomDraft?.panelId === panel.id ? zoomDraft.value : panel.zoom;
  const transformed = panel.rotation !== 0 || panel.mirror || panel.zoom !== MIN_ZOOM;

  const update = (updates: Record<string, unknown>) => void onUpdatePanel(panel.id, updates);
  const orient = (next: Orientation) => {
    update({ rotation: next.rotation, mirror: next.mirror });
  };
  const commitZoom = () => {
    if (zoomDraft?.panelId !== panel.id) return;
    const value = zoomDraft.value;
    if (value === panel.zoom) {
      setZoomDraft(null);
      return;
    }
    void onUpdatePanel(panel.id, { zoom: value }).finally(() => {
      setZoomDraft(null);
    });
  };

  return (
    <>
      <div className="field">
        <label htmlFor={fitId}>Fit</label>
        <select
          id={fitId}
          value={panel.fit ?? ""}
          onChange={(e) => {
            const v = e.target.value;
            update({ fit: v === "" ? null : v });
          }}
        >
          <option value="">Project default ({defaultFit})</option>
          <option value="cover">Cover (crop to fill)</option>
          <option value="contain">Contain (letterbox)</option>
        </select>
      </div>

      <div className="framing-tools" role="group" aria-label="Orientation">
        <button type="button" className="ghost icon-btn" aria-label="Rotate left" title="Rotate left" onClick={() => { orient(rotateCounterClockwise(orientation)); }}>
          <RotateCcwSquare size={16} aria-hidden />
        </button>
        <button type="button" className="ghost icon-btn" aria-label="Rotate right" title="Rotate right" onClick={() => { orient(rotateClockwise(orientation)); }}>
          <RotateCwSquare size={16} aria-hidden />
        </button>
        <button type="button" className="ghost icon-btn" aria-label="Flip horizontal" title="Flip horizontal" onClick={() => { orient(flipHorizontal(orientation)); }}>
          <FlipHorizontal2 size={16} aria-hidden />
        </button>
        <button type="button" className="ghost icon-btn" aria-label="Flip vertical" title="Flip vertical" onClick={() => { orient(flipVertical(orientation)); }}>
          <FlipVertical2 size={16} aria-hidden />
        </button>
        {transformed && (
          <button type="button" className="ghost framing-reset" onClick={() => { update({ rotation: 0, mirror: false, zoom: MIN_ZOOM }); }}>
            Reset
          </button>
        )}
      </div>

      <div className="zoom-field">
        <label htmlFor={zoomId}>Zoom</label>
        <input
          id={zoomId}
          type="range"
          min={MIN_ZOOM}
          max={MAX_ZOOM}
          step={0.05}
          value={zoom}
          onChange={(e) => {
            setZoomDraft({ panelId: panel.id, value: Number(e.target.value) });
          }}
          onPointerUp={commitZoom}
          onKeyUp={commitZoom}
          onBlur={commitZoom}
        />
        <output htmlFor={zoomId}>{Math.round(zoom * 100)}%</output>
      </div>

      {media && (
        <FocalPad
          imageSrc={media.type === "video" ? `/api/media/${String(media.id)}/thumb` : `/api/media/${String(media.id)}/file`}
          mediaSize={media.width && media.height ? { width: media.width, height: media.height } : null}
          orientation={orientation}
          focalX={panel.focal_x}
          focalY={panel.focal_y}
          onChange={(focal) => {
            update(focal);
          }}
        />
      )}
    </>
  );
}
