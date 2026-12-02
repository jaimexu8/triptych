import { getJson } from "../api";
import type { Item, MediaInfo, MediaItem } from "./types";

export const AHEAD = 3;
export const BEHIND = 1;
const MAX_BYTES = 256 * 1024 * 1024;
const MAX_CONCURRENT = 2;
const VIDEO_WARM_BYTES = 1024 * 1024;

export type Direction = 1 | -1;

export function preloadOrder(index: number, direction: Direction, total: number): number[] {
  const order: number[] = [];
  for (let step = 1; step <= AHEAD; step++) {
    order.push(index + direction * step);
    if (step <= BEHIND) order.push(index - direction * step);
  }
  return order.filter((i) => i >= 0 && i < total);
}

export function preloadable(item: Item | undefined): item is MediaItem {
  return item?.kind === "media" && !item.defer_load && item.status === "ok" && (item.type === "image" || item.type === "video");
}

function infoUrl(id: number): string {
  return `/api/media/${String(id)}`;
}

function bytesUrl(info: MediaInfo): string | null {
  const id = String(info.id);
  if (info.view === "image") return `/api/media/${id}/file`;
  if (info.view === "display") return `/api/media/${id}/display`;
  if (info.view === "video") return `/api/media/${id}/file`;
  return null;
}

interface Entry {
  info?: MediaInfo;
  infoLoad?: Promise<MediaInfo | null> | undefined;
  url?: string;
  bytes: number;
  done: boolean;
  controller?: AbortController | undefined;
  usedAt: number;
}

export interface PreloadDeps {
  fetchBytes: (url: string, init: RequestInit) => Promise<Response>;
  fetchInfo: (id: number) => Promise<MediaInfo>;
  createUrl: (blob: Blob) => string;
  revokeUrl: (url: string) => void;
  maxBytes?: number;
  maxConcurrent?: number;
}

const browserDeps: PreloadDeps = {
  fetchBytes: (url, init) => fetch(url, { credentials: "same-origin", cache: "no-store", ...init }),
  fetchInfo: (id) => getJson<MediaInfo>(infoUrl(id)),
  createUrl: (blob) => URL.createObjectURL(blob),
  revokeUrl: (url) => {
    URL.revokeObjectURL(url);
  },
};

export class Preloader {
  private entries = new Map<number, Entry>();
  private wanted: number[] = [];
  private active = 0;
  private clock = 0;
  private readonly maxBytes: number;
  private readonly maxConcurrent: number;

  constructor(private readonly deps: PreloadDeps = browserDeps) {
    this.maxBytes = deps.maxBytes ?? MAX_BYTES;
    this.maxConcurrent = deps.maxConcurrent ?? MAX_CONCURRENT;
  }

  info(id: number): MediaInfo | undefined {
    return this.entries.get(id)?.info;
  }

  imageUrl(id: number): string | undefined {
    const entry = this.entries.get(id);
    return entry?.info?.view === "video" ? undefined : entry?.url;
  }

  loadInfo(id: number): Promise<MediaInfo | null> {
    const entry = this.entry(id);
    entry.infoLoad ??= this.deps
      .fetchInfo(id)
      .then((info) => {
        entry.info = info;
        return info;
      })
      .catch(() => {
        entry.infoLoad = undefined;
        return null;
      });
    return entry.infoLoad;
  }

  remember(info: MediaInfo): void {
    this.entry(info.id).info = info;
  }

  want(current: number, ids: number[]): void {
    this.wanted = [current, ...ids.filter((id) => id !== current)];
    const keep = new Set(this.wanted);
    for (const [id, entry] of this.entries) {
      if (!keep.has(id) && entry.controller) {
        entry.controller.abort();
        entry.controller = undefined;
      }
    }
    for (const id of this.wanted) this.entry(id).usedAt = ++this.clock;
    this.evict();
    this.pump();
  }

  clear(): void {
    for (const entry of this.entries.values()) {
      entry.controller?.abort();
      if (entry.url) this.deps.revokeUrl(entry.url);
    }
    this.entries.clear();
    this.wanted = [];
  }

  get size(): number {
    let total = 0;
    for (const entry of this.entries.values()) total += entry.bytes;
    return total;
  }

  private entry(id: number): Entry {
    let entry = this.entries.get(id);
    if (!entry) {
      entry = { bytes: 0, done: false, usedAt: ++this.clock };
      this.entries.set(id, entry);
    }
    return entry;
  }

  private pump(): void {
    for (const id of this.wanted.slice(1)) {
      if (this.active >= this.maxConcurrent) return;
      const entry = this.entry(id);
      if (entry.done || entry.controller) continue;
      void this.fill(id, entry);
    }
  }

  private async fill(id: number, entry: Entry): Promise<void> {
    const controller = new AbortController();
    entry.controller = controller;
    this.active++;
    try {
      const info = entry.info ?? (await this.loadInfo(id));
      const url = info ? bytesUrl(info) : null;
      if (!info || !url || controller.signal.aborted) {
        entry.done = info !== null;
        return;
      }
      if (info.view === "video") {
        const warm = await this.deps.fetchBytes(url, {
          signal: controller.signal,
          headers: { Range: `bytes=0-${String(VIDEO_WARM_BYTES - 1)}` },
        });
        await warm.arrayBuffer();
        entry.done = true;
        return;
      }
      const response = await this.deps.fetchBytes(url, { signal: controller.signal });
      if (!response.ok) return;
      const blob = await response.blob();
      if (this.entries.get(id) !== entry) return;
      entry.url = this.deps.createUrl(blob);
      entry.bytes = blob.size;
      entry.done = true;
      this.evict();
    } catch {
      return;
    } finally {
      if (entry.controller === controller) entry.controller = undefined;
      this.active--;
      this.pump();
    }
  }

  private evict(): void {
    const keep = new Set(this.wanted);
    const candidates = [...this.entries.entries()].filter(([id]) => !keep.has(id)).sort((a, b) => a[1].usedAt - b[1].usedAt);
    let total = this.size;
    for (const [id, entry] of candidates) {
      if (total <= this.maxBytes && this.entries.size <= (AHEAD + BEHIND + 1) * 4) break;
      if (entry.url) this.deps.revokeUrl(entry.url);
      total -= entry.bytes;
      this.entries.delete(id);
    }
  }
}

export const preloader = new Preloader();
