import { useRef, type KeyboardEvent, type PointerEvent, type RefObject } from "react";

interface Props {
  paneRef: RefObject<HTMLElement | null>;
  height: number | null;
  min: number;
  max: () => number;
  label: string;
  onResize: (height: number | null) => void;
}

const KEY_STEP = 24;

export function PaneSplitter({ paneRef, height, min, max, label, onResize }: Props) {
  const drag = useRef<{ startY: number; startHeight: number } | null>(null);
  const clamp = (h: number) => Math.round(Math.max(min, Math.min(max(), h)));
  const current = () => height ?? paneRef.current?.getBoundingClientRect().height ?? min;

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { startY: e.clientY, startHeight: current() };
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    onResize(clamp(drag.current.startHeight + drag.current.startY - e.clientY));
  };

  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    drag.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowUp") onResize(clamp(current() + KEY_STEP));
    else if (e.key === "ArrowDown") onResize(clamp(current() - KEY_STEP));
    else if (e.key === "Home") onResize(clamp(min));
    else if (e.key === "End") onResize(clamp(max()));
    else if (e.key === "Enter") onResize(null);
    else return;
    e.preventDefault();
  };

  return (
    <div
      className="pane-splitter"
      role="separator"
      aria-orientation="horizontal"
      aria-label={label}
      aria-valuenow={height ?? undefined}
      aria-valuemin={min}
      tabIndex={0}
      title="Drag to resize. Double-click to reset."
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onDoubleClick={() => {
        onResize(null);
      }}
      onKeyDown={onKeyDown}
    />
  );
}
