export const THUMB_STEPS = [96, 120, 144, 180, 220, 260, 320, 400] as const;
export const THUMB_MIN = 96;
export const THUMB_MAX = 400;
export const THUMB_DEFAULT = 180;

export function zoomThumb(size: number, direction: "in" | "out"): number {
  if (direction === "in") return THUMB_STEPS.find((s) => s > size) ?? THUMB_MAX;
  return [...THUMB_STEPS].reverse().find((s) => s < size) ?? THUMB_MIN;
}
