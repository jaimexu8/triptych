export interface Selection {
  readonly all: boolean;
  readonly keys: ReadonlySet<string>;
  readonly anchor: number | null;
}

export const EMPTY: Selection = { all: false, keys: new Set(), anchor: null };

export function isSelected(sel: Selection, key: string): boolean {
  return sel.all ? !sel.keys.has(key) : sel.keys.has(key);
}

export function selectOnly(key: string, index: number): Selection {
  return { all: false, keys: new Set([key]), anchor: index };
}

export function toggle(sel: Selection, key: string, index: number): Selection {
  const keys = new Set(sel.keys);
  if (keys.has(key)) keys.delete(key);
  else keys.add(key);
  return { all: sel.all, keys, anchor: index };
}

export function selectRange(sel: Selection, rangeKeys: readonly string[], additive: boolean): Selection {
  if (!additive) return { all: false, keys: new Set(rangeKeys), anchor: sel.anchor };
  const keys = new Set(sel.keys);
  for (const key of rangeKeys) {
    if (sel.all) keys.delete(key);
    else keys.add(key);
  }
  return { all: sel.all, keys, anchor: sel.anchor };
}

export function union(base: Selection, extra: readonly string[]): Selection {
  return selectRange(base, extra, true);
}

export function selectAll(sel: Selection): Selection {
  return { all: true, keys: new Set(), anchor: sel.anchor };
}

export function count(sel: Selection, total: number): number {
  return sel.all ? Math.max(0, total - sel.keys.size) : sel.keys.size;
}

export function rangeBounds(a: number, b: number): [number, number] {
  return a <= b ? [a, b] : [b, a];
}

export type Direction = "left" | "right" | "up" | "down";

export function step(index: number | null, direction: Direction, columns: number, total: number): number | null {
  if (total === 0) return null;
  if (index === null) return 0;
  const delta = { left: -1, right: 1, up: -columns, down: columns }[direction];
  const next = index + delta;
  if (next < 0) return direction === "up" ? index : 0;
  if (next >= total) return direction === "down" ? index : total - 1;
  return next;
}

export function indicesInRect(
  rect: { left: number; top: number; right: number; bottom: number },
  layout: { columns: number; tileWidth: number; rowHeight: number; total: number },
): number[] {
  const { columns, tileWidth, rowHeight, total } = layout;
  const firstRow = Math.max(0, Math.floor(rect.top / rowHeight));
  const lastRow = Math.floor(rect.bottom / rowHeight);
  const firstCol = Math.max(0, Math.floor(rect.left / tileWidth));
  const lastCol = Math.min(columns - 1, Math.floor(rect.right / tileWidth));
  const hits: number[] = [];
  for (let row = firstRow; row <= lastRow; row++) {
    for (let col = firstCol; col <= lastCol; col++) {
      const index = row * columns + col;
      if (index < total) hits.push(index);
    }
  }
  return hits;
}
