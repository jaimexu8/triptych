import { useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { displayToSource, isQuarterTurn, orientationTransform, orientedBoxSize, sourceToDisplay, type Orientation, type Point } from "./panelFraming";

interface Props {
  imageSrc: string;
  mediaSize: { width: number; height: number } | null;
  orientation: Orientation;
  focalX: number;
  focalY: number;
  onChange: (focal: { focal_x: number; focal_y: number }) => void;
}

const MAX_PAD_HEIGHT = 220;

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
}

function round3(v: number): number {
  return Number(clamp01(v).toFixed(3));
}

function padStyle(mediaSize: Props["mediaSize"], orientation: Orientation): CSSProperties | undefined {
  if (!mediaSize || mediaSize.width <= 0 || mediaSize.height <= 0) return undefined;
  const [w, h] = isQuarterTurn(orientation.rotation) ? [mediaSize.height, mediaSize.width] : [mediaSize.width, mediaSize.height];
  return { aspectRatio: `${String(w)} / ${String(h)}`, width: `min(100%, ${String((MAX_PAD_HEIGHT * w) / h)}px)` };
}

export function FocalPad({ imageSrc, mediaSize, orientation, focalX, focalY, onChange }: Props) {
  const [drag, setDrag] = useState<Point | null>(null);
  const padRef = useRef<HTMLDivElement>(null);
  const shown = drag ?? sourceToDisplay({ x: focalX, y: focalY }, orientation);

  const commit = (display: Point) => {
    const source = displayToSource(display, orientation);
    onChange({ focal_x: round3(source.x), focal_y: round3(source.y) });
  };

  const pointFromEvent = (e: PointerEvent<HTMLDivElement>): Point | null => {
    const rect = padRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    return { x: clamp01((e.clientX - rect.left) / rect.width), y: clamp01((e.clientY - rect.top) / rect.height) };
  };

  const handleKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 0.1 : 0.05;
    let { x, y } = shown;
    if (e.key === "ArrowLeft") x -= step;
    else if (e.key === "ArrowRight") x += step;
    else if (e.key === "ArrowUp") y -= step;
    else if (e.key === "ArrowDown") y += step;
    else return;
    e.preventDefault();
    commit({ x: clamp01(x), y: clamp01(y) });
  };

  return (
    <>
      <div
        ref={padRef}
        className="focal-pad"
        style={padStyle(mediaSize, orientation)}
        tabIndex={0}
        role="application"
        aria-label={`Focal point (${String(Math.round(shown.x * 100))}%, ${String(Math.round(shown.y * 100))}%)`}
        onPointerDown={(e) => {
          const pt = pointFromEvent(e);
          if (!pt) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          setDrag(pt);
        }}
        onPointerMove={(e) => {
          if (!drag) return;
          const pt = pointFromEvent(e);
          if (pt) setDrag(pt);
        }}
        onPointerUp={(e) => {
          if (!drag) return;
          if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
          const pt = pointFromEvent(e) ?? drag;
          setDrag(null);
          commit(pt);
        }}
        onPointerCancel={() => {
          setDrag(null);
        }}
        onKeyDown={handleKey}
      >
        <img src={imageSrc} alt="" style={{ ...orientedBoxSize(orientation.rotation), transform: orientationTransform(orientation) }} />
        <div className="focal-marker" style={{ left: `${String(shown.x * 100)}%`, top: `${String(shown.y * 100)}%` }} />
      </div>
      <div className="focal-meta">
        <span>
          {Math.round(shown.x * 100)}% × {Math.round(shown.y * 100)}%
        </span>
        <button
          type="button"
          onClick={() => {
            onChange({ focal_x: 0.5, focal_y: 0.5 });
          }}
        >
          Center
        </button>
      </div>
    </>
  );
}
