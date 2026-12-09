export interface Box {
  w: number;
  h: number;
}

export interface NeighborSlot {
  box: Box;
  crop: boolean;
}

export interface NeighborLayout {
  current: Box;
  prev: NeighborSlot | null;
  next: NeighborSlot | null;
}

export const NEIGHBOR_GAP = 16;
/** Neighbors may crop up to this fraction of their ideal width. */
export const MAX_NEIGHBOR_CROP = 0.2;

export function fitContain(media: Box, stage: Box): Box {
  const scale = Math.min(1, stage.w / media.w, stage.h / media.h);
  return { w: Math.floor(media.w * scale), h: Math.floor(media.h * scale) };
}

function tryFit(neighbor: Box | null, height: number, room: number): NeighborSlot | null {
  if (!neighbor || neighbor.w <= 0 || neighbor.h <= 0 || room <= 0) return null;
  const idealWidth = Math.floor((height * neighbor.w) / neighbor.h);
  if (idealWidth + NEIGHBOR_GAP <= room) return { box: { w: idealWidth, h: height }, crop: false };
  const croppedWidth = room - NEIGHBOR_GAP;
  if (croppedWidth > 0 && croppedWidth / idealWidth >= 1 - MAX_NEIGHBOR_CROP) {
    return { box: { w: croppedWidth, h: height }, crop: true };
  }
  return null;
}

export function layoutNeighbors(
  stage: Box,
  current: Box,
  prev: Box | null,
  next: Box | null,
  _skipFit = false,
): NeighborLayout {
  const shown = fitContain(current, stage);
  const room = (stage.w - shown.w) / 2;
  return {
    current: shown,
    prev: tryFit(prev, shown.h, room),
    next: tryFit(next, shown.h, room),
  };
}

/** Walk candidate neighbor boxes until one fits (with crop budget) or candidates are exhausted. */
export function pickNeighbor(
  candidates: readonly Box[],
  height: number,
  room: number,
  skipFit: boolean,
): { slot: NeighborSlot; index: number } | null {
  for (let i = 0; i < candidates.length; i++) {
    const slot = tryFit(candidates[i] ?? null, height, room);
    if (slot) return { slot, index: i };
    if (!skipFit) return null;
  }
  return null;
}
