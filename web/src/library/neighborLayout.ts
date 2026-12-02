export interface Box {
  w: number;
  h: number;
}

export interface NeighborLayout {
  current: Box;
  prev: Box | null;
  next: Box | null;
}

export const NEIGHBOR_GAP = 16;

export function fitContain(media: Box, stage: Box): Box {
  const scale = Math.min(1, stage.w / media.w, stage.h / media.h);
  return { w: Math.floor(media.w * scale), h: Math.floor(media.h * scale) };
}

function besideCurrent(neighbor: Box | null, height: number, room: number): Box | null {
  if (!neighbor || neighbor.w <= 0 || neighbor.h <= 0) return null;
  const width = Math.floor((height * neighbor.w) / neighbor.h);
  return width + NEIGHBOR_GAP <= room ? { w: width, h: height } : null;
}

export function layoutNeighbors(stage: Box, current: Box, prev: Box | null, next: Box | null): NeighborLayout {
  const shown = fitContain(current, stage);
  const room = (stage.w - shown.w) / 2;
  return { current: shown, prev: besideCurrent(prev, shown.h, room), next: besideCurrent(next, shown.h, room) };
}
