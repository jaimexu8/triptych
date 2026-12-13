import { send } from "../api";
import type { MediaItem } from "./types";

export const BROWSER_VIDEO = new Set(["mp4", "m4v", "mov", "webm"]);
export const BROWSER_IMAGE = new Set(["jpg", "jpeg", "png", "webp", "gif", "avif"]);

export function thumbUrl(item: MediaItem): string {
  return `/api/media/${String(item.id)}/thumb`;
}

export const PDF_PAGE_WIDTHS = [480, 960, 1440, 1920, 2560];

export function pdfPageUrl(id: number, page: number, cssWidth: number, pixelRatio: number): string {
  const wanted = cssWidth * pixelRatio;
  const width = PDF_PAGE_WIDTHS.find((w) => w >= wanted) ?? PDF_PAGE_WIDTHS[PDF_PAGE_WIDTHS.length - 1] ?? 960;
  return `/api/media/${String(id)}/pages/${String(page)}?width=${String(width)}`;
}

export function fileUrl(id: number): string {
  return `/api/media/${String(id)}/file`;
}

export function videoPlaybackUrl(id: number, ext: string): string {
  return BROWSER_VIDEO.has(ext.toLowerCase()) ? fileUrl(id) : `/api/media/${String(id)}/stream`;
}

const RETRY_AFTER_MS = 10_000;
const requested = new Map<number, number>();
let queued: number[] = [];
let flushTimer: number | null = null;

function canHaveThumb(item: MediaItem): boolean {
  return !item.has_thumb && item.status === "ok" && (item.type === "image" || item.type === "video" || item.type === "pdf");
}

export function wantsThumb(item: MediaItem): boolean {
  return canHaveThumb(item) && !item.defer_load;
}

function enqueueThumb(item: MediaItem, now: number): void {
  const last = requested.get(item.id);
  if (last !== undefined && now - last < RETRY_AFTER_MS) return;
  requested.set(item.id, now);
  queued.push(item.id);
}

export function requestThumbs(items: readonly MediaItem[], now: number = Date.now()): void {
  for (const item of items) {
    if (wantsThumb(item)) enqueueThumb(item, now);
    else requested.delete(item.id);
  }
  scheduleFlush();
}

export function requestThumbOnInteraction(item: MediaItem, now: number = Date.now()): void {
  if (!canHaveThumb(item)) return;
  enqueueThumb(item, now);
  scheduleFlush();
}

function scheduleFlush(): void {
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
