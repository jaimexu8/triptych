export const DRAG_TYPE = "application/x-triptych-items";
export const SLIDE_DRAG_TYPE = "application/x-triptych-slide";

export function parseDraggedMediaId(dt: DataTransfer): number | null {
  const raw = dt.getData(DRAG_TYPE) || dt.getData("text/plain");
  const match = /^m:(\d+)$/.exec(raw.trim());
  return match ? Number(match[1]) : null;
}
export const CLIP_DRAG_TYPE = "application/x-triptych-clip";
