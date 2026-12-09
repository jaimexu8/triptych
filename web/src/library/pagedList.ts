import { getJson } from "../api";
import type { BrowsePage, BrowseParams, Crumb, Item } from "./types";

export const PAGE = 200;

function params(p: BrowseParams): Record<string, string | number | boolean | null> {
  return {
    view: p.view,
    folder_id: p.folder_id,
    flat: p.flat,
    sort: p.sort,
    desc: p.desc,
    seed: p.seed,
    search: p.search ?? null,
  };
}

export class PagedList {
  total = 0;
  folders = 0;
  breadcrumb: Crumb[] = [];
  loaded = false;
  failed = false;
  private pages = new Map<number, Item[]>();
  private stale = new Set<number>();
  private touched = new Set<number>();
  private active = new Set<number>([0]);
  private inflight = new Set<number>();
  private listeners = new Set<() => void>();
  private version = 0;
  private disposed = false;

  constructor(readonly query: BrowseParams) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getVersion = (): number => this.version;

  dispose(): void {
    this.disposed = true;
    this.listeners.clear();
  }

  item(index: number): Item | undefined {
    return this.pages.get(Math.floor(index / PAGE))?.[index % PAGE];
  }

  indexOfKey(key: string): number | null {
    for (const [page, items] of this.pages) {
      const at = items.findIndex((i) => i.key === key);
      if (at >= 0) return page * PAGE + at;
    }
    return null;
  }

  ensure(start: number, end: number): void {
    const last = Math.min(end, Math.max(0, this.total - 1));
    for (let page = Math.floor(Math.max(0, start) / PAGE); page <= Math.floor(last / PAGE); page++) {
      this.touched.add(page);
      if (!this.pages.has(page) || this.stale.has(page)) void this.fetchPage(page, true);
    }
  }

  async itemAt(index: number): Promise<Item | undefined> {
    const page = Math.floor(index / PAGE);
    if (!this.pages.has(page)) await this.fetchPage(page);
    return this.item(index);
  }

  load(): Promise<void> {
    return this.fetchPage(0);
  }

  refresh(): void {
    if (this.touched.size > 0) {
      this.active = this.touched;
      this.touched = new Set();
    }
    for (const page of this.pages.keys()) if (!this.active.has(page)) this.stale.add(page);
    for (const page of this.active) void this.fetchPage(page, true);
  }

  async keys(start: number, end: number): Promise<string[]> {
    const result = await getJson<{ keys: string[] }>("/api/browse/keys", {
      ...params(this.query),
      offset: start,
      limit: end - start + 1,
    });
    return result.keys;
  }

  private async fetchPage(page: number, force = false): Promise<void> {
    if (this.inflight.has(page) || (!force && this.pages.has(page))) return;
    this.inflight.add(page);
    try {
      const data = await getJson<BrowsePage>("/api/browse", { ...params(this.query), offset: page * PAGE, limit: PAGE });
      if (this.disposed) return;
      if (data.total !== this.total) {
        for (const key of [...this.pages.keys()]) {
          if (key * PAGE >= data.total) {
            this.pages.delete(key);
            this.stale.delete(key);
          }
        }
      }
      this.total = data.total;
      this.folders = data.folders;
      this.breadcrumb = data.breadcrumb;
      this.pages.set(page, data.items);
      this.stale.delete(page);
      this.loaded = true;
      this.failed = false;
    } catch {
      this.failed = true;
    } finally {
      this.inflight.delete(page);
      this.version++;
      for (const listener of this.listeners) listener();
    }
  }
}
