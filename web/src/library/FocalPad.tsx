import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

interface Props {
  imageSrc: string;
  focalX: number;
  focalY: number;
  onChange: (focal: { focal_x: number; focal_y: number }) => void;
}

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
}

export function FocalPad({ imageSrc, focalX, focalY, onChange }: Props) {
  const [drag, setDrag] = useState<{ x: number; y: number } | null>(null);
  const padRef = useRef<HTMLDivElement>(null);
  const x = drag?.x ?? focalX;
  const y = drag?.y ?? focalY;

  const pointFromEvent = (e: PointerEvent<HTMLDivElement>): { x: number; y: number } | null => {
    const rect = padRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: Number(clamp01((e.clientX - rect.left) / rect.width).toFixed(3)),
      y: Number(clamp01((e.clientY - rect.top) / rect.height).toFixed(3)),
    };
  };

  const handleKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 0.1 : 0.05;
    let nx = focalX;
    let ny = focalY;
    if (e.key === "ArrowLeft") nx = clamp01(nx - step);
    else if (e.key === "ArrowRight") nx = clamp01(nx + step);
    else if (e.key === "ArrowUp") ny = clamp01(ny - step);
    else if (e.key === "ArrowDown") ny = clamp01(ny + step);
    else return;
    e.preventDefault();
    onChange({ focal_x: Number(nx.toFixed(3)), focal_y: Number(ny.toFixed(3)) });
  };

  return (
    <>
      <div
        ref={padRef}
        className="focal-pad"
        tabIndex={0}
        role="application"
        aria-label={`Focal point (${String(Math.round(x * 100))}%, ${String(Math.round(y * 100))}%)`}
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
          onChange({ focal_x: pt.x, focal_y: pt.y });
        }}
        onPointerCancel={() => {
          setDrag(null);
        }}
        onKeyDown={handleKey}
      >
        <img src={imageSrc} alt="" />
        <div className="focal-marker" style={{ left: `${String(x * 100)}%`, top: `${String(y * 100)}%` }} />
      </div>
      <div className="focal-meta">
        <span>
          {Math.round(x * 100)}% × {Math.round(y * 100)}%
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
