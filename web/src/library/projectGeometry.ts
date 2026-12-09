import type { ProjectPanelGeometry } from "./types";

export interface PixelRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface PanelCssRect {
  left: string;
  top: string;
  width: string;
  height: string;
}

export interface LayoutPresetOption {
  id: string;
  label: string;
}

export interface CanvasPreset {
  id: string;
  label: string;
  width: number;
  height: number;
}

export const CANVAS_PRESETS: readonly CanvasPreset[] = [
  { id: "16:9", label: "16:9 Widescreen (1920 × 1080)", width: 1920, height: 1080 },
  { id: "4:3", label: "4:3 Classic (1440 × 1080)", width: 1440, height: 1080 },
  { id: "1:1", label: "1:1 Square (1080 × 1080)", width: 1080, height: 1080 },
  { id: "9:16", label: "9:16 Vertical (1080 × 1920)", width: 1080, height: 1920 },
];

export const LAYOUT_PRESET_OPTIONS: readonly LayoutPresetOption[] = [
  { id: "full", label: "Full" },
  { id: "row-2", label: "2-up" },
  { id: "row-3", label: "3-up" },
  { id: "row-4", label: "4-up" },
  { id: "grid-2x2", label: "2×2 Grid" },
  { id: "large-left-2-stacked", label: "1 Large + 2 Stacked" },
  { id: "col-3", label: "3 Vertical" },
];

export const PRESET_LAYOUTS: Readonly<Record<string, readonly ProjectPanelGeometry[]>> = {
  full: [{ x: 0, y: 0, w: 1, h: 1 }],
  "row-2": [
    { x: 0, y: 0, w: 0.5, h: 1 },
    { x: 0.5, y: 0, w: 0.5, h: 1 },
  ],
  "row-3": [
    { x: 0, y: 0, w: 1 / 3, h: 1 },
    { x: 1 / 3, y: 0, w: 1 / 3, h: 1 },
    { x: 2 / 3, y: 0, w: 1 / 3, h: 1 },
  ],
  "row-4": [
    { x: 0, y: 0, w: 0.25, h: 1 },
    { x: 0.25, y: 0, w: 0.25, h: 1 },
    { x: 0.5, y: 0, w: 0.25, h: 1 },
    { x: 0.75, y: 0, w: 0.25, h: 1 },
  ],
  "grid-2x2": [
    { x: 0, y: 0, w: 0.5, h: 0.5 },
    { x: 0.5, y: 0, w: 0.5, h: 0.5 },
    { x: 0, y: 0.5, w: 0.5, h: 0.5 },
    { x: 0.5, y: 0.5, w: 0.5, h: 0.5 },
  ],
  "large-left-2-stacked": [
    { x: 0, y: 0, w: 2 / 3, h: 1 },
    { x: 2 / 3, y: 0, w: 1 / 3, h: 0.5 },
    { x: 2 / 3, y: 0.5, w: 1 / 3, h: 0.5 },
  ],
  "col-3": [
    { x: 0, y: 0, w: 1, h: 1 / 3 },
    { x: 0, y: 1 / 3, w: 1, h: 1 / 3 },
    { x: 0, y: 2 / 3, w: 1, h: 1 / 3 },
  ],
};

export function computePanelPixelRect(
  panel: ProjectPanelGeometry,
  canvasWidth: number,
  canvasHeight: number,
  margin: number,
  gap: number,
): PixelRect {
  const innerW = Math.max(0, canvasWidth - 2 * margin);
  const innerH = Math.max(0, canvasHeight - 2 * margin);
  return {
    left: margin + panel.x * (innerW + gap),
    top: margin + panel.y * (innerH + gap),
    width: Math.max(0, panel.w * (innerW + gap) - gap),
    height: Math.max(0, panel.h * (innerH + gap) - gap),
  };
}

export function computePanelCssRect(
  panel: ProjectPanelGeometry,
  canvasWidth: number,
  canvasHeight: number,
  margin: number,
  gap: number,
): PanelCssRect {
  const rect = computePanelPixelRect(panel, canvasWidth, canvasHeight, margin, gap);
  const safeW = canvasWidth > 0 ? canvasWidth : 1;
  const safeH = canvasHeight > 0 ? canvasHeight : 1;
  return {
    left: `${String((rect.left / safeW) * 100)}%`,
    top: `${String((rect.top / safeH) * 100)}%`,
    width: `${String((rect.width / safeW) * 100)}%`,
    height: `${String((rect.height / safeH) * 100)}%`,
  };
}

const EPS = 1e-4;
const MIN_PANEL_SIZE = 0.1;

export interface LayoutDivider {
  id: string;
  orientation: "vertical" | "horizontal";
  pos: number;
  start: number;
  end: number;
  beforeIndices: number[];
  afterIndices: number[];
}

export function splitPanelRect(
  panels: readonly ProjectPanelGeometry[],
  index: number,
  axis: "horizontal" | "vertical",
): ProjectPanelGeometry[] {
  const target = panels[index];
  if (!target) return [...panels];
  if (axis === "horizontal") {
    if (target.w / 2 < MIN_PANEL_SIZE) return [...panels];
    const half = target.w / 2;
    const first: ProjectPanelGeometry = { x: target.x, y: target.y, w: half, h: target.h };
    const second: ProjectPanelGeometry = { x: target.x + half, y: target.y, w: half, h: target.h };
    return [...panels.slice(0, index), first, second, ...panels.slice(index + 1)];
  }
  if (target.h / 2 < MIN_PANEL_SIZE) return [...panels];
  const half = target.h / 2;
  const first: ProjectPanelGeometry = { x: target.x, y: target.y, w: target.w, h: half };
  const second: ProjectPanelGeometry = { x: target.x, y: target.y + half, w: target.w, h: half };
  return [...panels.slice(0, index), first, second, ...panels.slice(index + 1)];
}

export function removePanelRect(panels: readonly ProjectPanelGeometry[], index: number): ProjectPanelGeometry[] {
  if (panels.length <= 1) return [...panels];
  const target = panels[index];
  if (!target) return [...panels];

  for (let i = 0; i < panels.length; i++) {
    if (i === index) continue;
    const other = panels[i];
    if (!other) continue;
    const sameY = Math.abs(other.y - target.y) < EPS && Math.abs(other.h - target.h) < EPS;
    if (sameY && Math.abs(other.x + other.w - target.x) < EPS) {
      const merged: ProjectPanelGeometry = { x: other.x, y: other.y, w: other.w + target.w, h: other.h };
      return panels.filter((_, idx) => idx !== index).map((p, idx) => (idx === (i < index ? i : i - 1) ? merged : p));
    }
    if (sameY && Math.abs(target.x + target.w - other.x) < EPS) {
      const merged: ProjectPanelGeometry = { x: target.x, y: other.y, w: other.w + target.w, h: other.h };
      return panels.filter((_, idx) => idx !== index).map((p, idx) => (idx === (i < index ? i : i - 1) ? merged : p));
    }
    const sameX = Math.abs(other.x - target.x) < EPS && Math.abs(other.w - target.w) < EPS;
    if (sameX && Math.abs(other.y + other.h - target.y) < EPS) {
      const merged: ProjectPanelGeometry = { x: other.x, y: other.y, w: other.w, h: other.h + target.h };
      return panels.filter((_, idx) => idx !== index).map((p, idx) => (idx === (i < index ? i : i - 1) ? merged : p));
    }
    if (sameX && Math.abs(target.y + target.h - other.y) < EPS) {
      const merged: ProjectPanelGeometry = { x: other.x, y: target.y, w: other.w, h: other.h + target.h };
      return panels.filter((_, idx) => idx !== index).map((p, idx) => (idx === (i < index ? i : i - 1) ? merged : p));
    }
  }
  return [...panels];
}

export function findLayoutDividers(panels: readonly ProjectPanelGeometry[]): LayoutDivider[] {
  const dividers: LayoutDivider[] = [];
  const verticalEdges = new Set<number>();
  const horizontalEdges = new Set<number>();

  for (const p of panels) {
    const right = p.x + p.w;
    const bottom = p.y + p.h;
    if (right > EPS && right < 1 - EPS) verticalEdges.add(Number(right.toFixed(4)));
    if (bottom > EPS && bottom < 1 - EPS) horizontalEdges.add(Number(bottom.toFixed(4)));
  }

  for (const pos of verticalEdges) {
    const beforeIndices: number[] = [];
    const afterIndices: number[] = [];
    let minY = 1;
    let maxY = 0;
    panels.forEach((p, idx) => {
      if (Math.abs(p.x + p.w - pos) < EPS) {
        beforeIndices.push(idx);
        minY = Math.min(minY, p.y);
        maxY = Math.max(maxY, p.y + p.h);
      } else if (Math.abs(p.x - pos) < EPS) {
        afterIndices.push(idx);
        minY = Math.min(minY, p.y);
        maxY = Math.max(maxY, p.y + p.h);
      }
    });
    if (beforeIndices.length > 0 && afterIndices.length > 0) {
      dividers.push({
        id: `v:${String(pos)}`,
        orientation: "vertical",
        pos,
        start: minY,
        end: maxY,
        beforeIndices,
        afterIndices,
      });
    }
  }

  for (const pos of horizontalEdges) {
    const beforeIndices: number[] = [];
    const afterIndices: number[] = [];
    let minX = 1;
    let maxX = 0;
    panels.forEach((p, idx) => {
      if (Math.abs(p.y + p.h - pos) < EPS) {
        beforeIndices.push(idx);
        minX = Math.min(minX, p.x);
        maxX = Math.max(maxX, p.x + p.w);
      } else if (Math.abs(p.y - pos) < EPS) {
        afterIndices.push(idx);
        minX = Math.min(minX, p.x);
        maxX = Math.max(maxX, p.x + p.w);
      }
    });
    if (beforeIndices.length > 0 && afterIndices.length > 0) {
      dividers.push({
        id: `h:${String(pos)}`,
        orientation: "horizontal",
        pos,
        start: minX,
        end: maxX,
        beforeIndices,
        afterIndices,
      });
    }
  }

  return dividers;
}

export function moveLayoutDivider(
  panels: readonly ProjectPanelGeometry[],
  divider: LayoutDivider,
  nextPos: number,
): ProjectPanelGeometry[] {
  let minAllowed = 0;
  let maxAllowed = 1;

  if (divider.orientation === "vertical") {
    for (const idx of divider.beforeIndices) {
      const p = panels[idx];
      if (p) minAllowed = Math.max(minAllowed, p.x + MIN_PANEL_SIZE);
    }
    for (const idx of divider.afterIndices) {
      const p = panels[idx];
      if (p) maxAllowed = Math.min(maxAllowed, p.x + p.w - MIN_PANEL_SIZE);
    }
    const clamped = Math.max(minAllowed, Math.min(maxAllowed, nextPos));
    return panels.map((p, idx) => {
      if (divider.beforeIndices.includes(idx)) {
        return { ...p, w: clamped - p.x };
      }
      if (divider.afterIndices.includes(idx)) {
        const right = p.x + p.w;
        return { ...p, x: clamped, w: right - clamped };
      }
      return p;
    });
  }

  for (const idx of divider.beforeIndices) {
    const p = panels[idx];
    if (p) minAllowed = Math.max(minAllowed, p.y + MIN_PANEL_SIZE);
  }
  for (const idx of divider.afterIndices) {
    const p = panels[idx];
    if (p) maxAllowed = Math.min(maxAllowed, p.y + p.h - MIN_PANEL_SIZE);
  }
  const clamped = Math.max(minAllowed, Math.min(maxAllowed, nextPos));
  return panels.map((p, idx) => {
    if (divider.beforeIndices.includes(idx)) {
      return { ...p, h: clamped - p.y };
    }
    if (divider.afterIndices.includes(idx)) {
      const bottom = p.y + p.h;
      return { ...p, y: clamped, h: bottom - clamped };
    }
    return p;
  });
}
