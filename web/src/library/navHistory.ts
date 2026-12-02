import type { Nav } from "./Chrome";

export interface NavSnapshot {
  nav: Nav;
  focusOpen: boolean;
  focusKey: string | null;
  openProject: { id: number; name: string } | null;
}

export interface HistoryEntry extends NavSnapshot {
  triptychNav: true;
  index: number;
}

export function sameNav(a: Nav, b: Nav): boolean {
  return (
    a.view === b.view &&
    a.folderId === b.folderId &&
    a.flat === b.flat &&
    (a.projectId ?? null) === (b.projectId ?? null) &&
    (a.zipMediaId ?? null) === (b.zipMediaId ?? null) &&
    (a.zipSubpath ?? "") === (b.zipSubpath ?? "") &&
    (a.zipEntryPath ?? null) === (b.zipEntryPath ?? null)
  );
}

export function sameSnapshot(a: NavSnapshot, b: NavSnapshot): boolean {
  if (!sameNav(a.nav, b.nav)) return false;
  if (a.focusOpen !== b.focusOpen) return false;
  if ((a.openProject?.id ?? null) !== (b.openProject?.id ?? null)) return false;
  if (a.focusOpen && a.focusKey !== b.focusKey) return false;
  return true;
}

export function isHistoryEntry(value: unknown): value is HistoryEntry {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  return (
    candidate.triptychNav === true &&
    typeof candidate.index === "number" &&
    typeof candidate.focusOpen === "boolean" &&
    typeof candidate.nav === "object" &&
    candidate.nav !== null
  );
}

export class NavHistoryStack {
  private readonly initial: HistoryEntry;
  private entries: HistoryEntry[];
  private cursor: number;

  constructor(initial: NavSnapshot) {
    this.initial = { triptychNav: true, index: 0, ...initial };
    this.entries = [this.initial];
    this.cursor = 0;
  }

  current(): HistoryEntry {
    return this.entries[this.cursor] ?? this.initial;
  }

  previous(): HistoryEntry | null {
    return this.cursor > 0 ? (this.entries[this.cursor - 1] ?? null) : null;
  }

  canGoBack(): boolean {
    return this.cursor > 0;
  }

  canGoForward(): boolean {
    return this.cursor < this.entries.length - 1;
  }

  push(snapshot: NavSnapshot): { entry: HistoryEntry; pushed: boolean } {
    const cur = this.current();
    if (sameSnapshot(cur, snapshot)) {
      const updated: HistoryEntry = { triptychNav: true, index: cur.index, ...snapshot };
      this.entries[this.cursor] = updated;
      return { entry: updated, pushed: false };
    }
    const nextIndex = this.cursor + 1;
    const entry: HistoryEntry = { triptychNav: true, index: nextIndex, ...snapshot };
    this.entries = [...this.entries.slice(0, nextIndex), entry];
    this.cursor = nextIndex;
    return { entry, pushed: true };
  }

  replace(snapshot: NavSnapshot): HistoryEntry {
    const updated: HistoryEntry = { triptychNav: true, index: this.cursor, ...snapshot };
    this.entries[this.cursor] = updated;
    return updated;
  }

  syncToPopped(entry: HistoryEntry): HistoryEntry {
    if (entry.index >= 0) {
      while (this.entries.length <= entry.index) {
        this.entries.push(entry);
      }
      this.entries[entry.index] = entry;
      this.cursor = entry.index;
    }
    return entry;
  }
}
