import { send } from "../api";
import type { MediaItem } from "./types";

export const BROWSER_VIDEO = new Set(["mp4", "m4v", "mov", "webm"]);
export const BROWSER_IMAGE = new Set(["jpg", "jpeg", "png", "webp", "gif", "avif"]);

export function thumbUrl(item: MediaItem): string {
  return `/api/media/${String(item.id)}/thumb`;
}

export function fileUrl(id: number): string {
  return `/api/media/${String(id)}/file`;
}

const requested = new Set<number>();
let queued: number[] = [];
let flushTimer: number | null = null;

export function wantsThumb(item: MediaItem): boolean {
  return !item.has_thumb && item.status === "ok" && (item.type === "image" || item.type === "video");
}

export function requestThumbs(items: readonly MediaItem[]): void {
  for (const item of items) {
    if (wantsThumb(item) && !requested.has(item.id)) {
      requested.add(item.id);
      queued.push(item.id);
    }
  }
  if (queued.length === 0 || flushTimer !== null) return;
  flushTimer = window.setTimeout(() => {
    const ids = queued;
    queued = [];
    flushTimer = null;
    void send("POST", "/api/thumbs/request", { ids }).catch(() => {
      for (const id of ids) requested.delete(id);
    });
  }, 100);
}
