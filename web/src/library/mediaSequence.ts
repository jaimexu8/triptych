import type { Item } from "./types";

export function isFocusableMedia(item: Item | undefined | null): item is Item & { kind: "media" } {
  if (item?.kind !== "media") return false;
  return item.type === "image" || item.type === "video" || item.type === "pdf";
}

/** Collect list indices that focus view can step through (displayable media only). */
export function mediaIndices(items: readonly (Item | undefined)[], total: number): number[] {
  const out: number[] = [];
  for (let i = 0; i < total; i++) {
    if (isFocusableMedia(items[i] ?? null)) out.push(i);
  }
  return out;
}

export function stepMedia(
  mediaIdxs: readonly number[],
  currentListIndex: number,
  dir: -1 | 1,
): number | null {
  if (mediaIdxs.length === 0) return null;
  const pos = mediaIdxs.indexOf(currentListIndex);
  if (pos === -1) {
    // Land on nearest media in the step direction, wrapping if needed.
    if (dir === 1) {
      const next = mediaIdxs.find((i) => i > currentListIndex);
      return next ?? mediaIdxs[0] ?? null;
    }
    for (let i = mediaIdxs.length - 1; i >= 0; i -= 1) {
      const idx = mediaIdxs[i];
      if (idx !== undefined && idx < currentListIndex) return idx;
    }
    return mediaIdxs.at(-1) ?? null;
  }
  const nextPos = (pos + dir + mediaIdxs.length) % mediaIdxs.length;
  return mediaIdxs[nextPos] ?? null;
}

export function mediaPosition(mediaIdxs: readonly number[], currentListIndex: number): { n: number; m: number } {
  const pos = mediaIdxs.indexOf(currentListIndex);
  return { n: pos === -1 ? 0 : pos + 1, m: mediaIdxs.length };
}
