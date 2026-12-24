import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ApiError, getJson, send } from "../api";
import { SettingsPage } from "../settings/SettingsPage";
import { type ActiveUpload, Hotbar, HotbarTab, isLibraryView, ViewerBar, type Nav, Sidebar, StatusBar, TopBar } from "./Chrome";
import { isFocusableMedia, mediaIndices, mediaPosition, stepMedia } from "./mediaSequence";
import { DRAG_TYPE } from "./drag";
import { DuplicatesPage } from "./DuplicatesPage";
import { TrashPage } from "./TrashPage";
import { ProjectEditor } from "./ProjectEditor";
import { ProjectsPage } from "./ProjectsPage";
import {
  BatchRenameModal,
  CheatSheetModal,
  ConfirmModal,
  DuplicateUploadModal,
  HistoryModal,
  MoveModal,
  NewFolderModal,
  SingleRenameModal,
} from "./FileModals";
import { Filmstrip } from "./Filmstrip";
import { FocusView } from "./FocusView";
import { Loading } from "./Loading";
import { formatBytes } from "./format";
import { Grid, type GridLayout, type RubberBand } from "./Grid";
import { bindingOf, isTyping, resolveKeymap, type ActionId } from "./keymap";
import { THUMB_DEFAULT, zoomThumb } from "./thumbZoom";
import { ListView } from "./ListView";
import { isHistoryEntry, NavHistoryStack, sameNav, type NavSnapshot } from "./navHistory";
import { PagedList } from "./pagedList";
import {
  count,
  EMPTY,
  isSelected,
  rangeBounds,
  selectAll,
  selectOnly,
  selectRange,
  type Selection,
  step,
  toggle,
  union,
  type Direction,
} from "./selection";
import { TagPicker } from "./TagPicker";
import { TagBrowser } from "./TagBrowser";
import { tagClause } from "./tagTree";
import { ToastContainer, type ToastInfo } from "./Toast";
import { type UndoResult, undoMessage } from "./undo";
import { ImportLinksModal } from "./ImportLinksModal";
import { importMessages } from "./importLinks";
import { type DuplicateUpload, hasFiles, uploadFiles } from "./upload";
import { ZipView } from "./ZipView";
import type {
  ActionBatch,
  BatchJob,
  BrowseParams,
  DriveStatus,
  Item,
  MediaItem,
  PinnedTag,
  SavedView,
  Settings,
  Status,
  Tag,
  Targets,
  View,
} from "./types";

const STATUS_POLL_MS = 2000;
const TOAST_MS = 6000;
const CONFIRM_TRASH_AT = 10;
const RECENT_TARGETS = 5;
const HOME: Nav = { view: "all", folderId: null, flat: true };
const SETTINGS: Nav = { view: "settings", folderId: null, flat: false };
const NO_TARGETS: Targets = { media_ids: [], folder_ids: [] };

interface Remembered {
  nav: Nav;
  focusKey: string | null;
  focusOpen: boolean;
}

interface Confirm {
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
  onConfirm: () => void;
}

let remembered: Remembered | null = null;

function plural(n: number, noun: string): string {
  return `${String(n)} ${noun}${n === 1 ? "" : "s"}`;
}

function targetsOfKeys(keys: Iterable<string>): Targets {
  const targets: Targets = { media_ids: [], folder_ids: [] };
  for (const key of keys) {
    const [prefix, raw] = key.split(":");
    if (raw) (prefix === "f" ? targets.folder_ids : targets.media_ids).push(Number(raw));
  }
  return targets;
}

function size(t: Targets): number {
  return t.media_ids.length + t.folder_ids.length;
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

interface TrackedJob {
  id: string;
  onFinish: ((job: BatchJob) => void) | undefined;
}

export function withResumed(tracked: TrackedJob[], active: readonly BatchJob[]): TrackedJob[] {
  const found = active.filter((job) => job.resumed === true && !tracked.some((t) => t.id === job.id));
  return found.length === 0 ? tracked : [...tracked, ...found.map(({ id }) => ({ id, onFinish: undefined }))];
}

export function onlyOfType(items: Iterable<Item | undefined>, type: MediaItem["type"]): MediaItem[] {
  const picked: MediaItem[] = [];
  for (const item of items) {
    if (item?.kind !== "media" || item.type !== type) return [];
    picked.push(item);
  }
  return picked;
}

export function resolveNextImportant(
  targets: Targets,
  explicitTargets: boolean,
  nextImportant: boolean | undefined,
  focusItem: Pick<Item, "important"> | undefined,
  lookupItem: (key: string) => Pick<Item, "important"> | undefined,
): boolean {
  if (nextImportant !== undefined) return nextImportant;
  if (!explicitTargets) return !(focusItem?.important ?? false);
  const firstKey =
    targets.media_ids[0] !== undefined
      ? `m:${String(targets.media_ids[0])}`
      : targets.folder_ids[0] !== undefined
        ? `f:${String(targets.folder_ids[0])}`
        : null;
  const current = firstKey ? lookupItem(firstKey) : undefined;
  return !(current?.important ?? false);
}

const ARROWS: Record<string, Direction> = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };

function initialSnapshot(): { snapshot: NavSnapshot; restored: boolean } {
  if (remembered !== null) {
    return {
      snapshot: {
        nav: remembered.nav,
        focusOpen: remembered.focusOpen,
        focusKey: remembered.focusKey,
        openProject: null,
      },
      restored: true,
    };
  }
  const fromHistory: unknown = typeof window !== "undefined" ? window.history.state : null;
  if (isHistoryEntry(fromHistory)) {
    return {
      snapshot: {
        nav: fromHistory.nav,
        focusOpen: fromHistory.focusOpen,
        focusKey: fromHistory.focusKey,
        openProject: fromHistory.openProject,
      },
      restored: true,
    };
  }
  return {
    snapshot: { nav: SETTINGS, focusOpen: false, focusKey: null, openProject: null },
    restored: false,
  };
}

export function Home({ onLock, onQuit }: { onLock: () => void; onQuit: ((emptyTrash: boolean) => void) | null }) {
  const [boot] = useState(initialSnapshot);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [nav, setNav] = useState<Nav>(boot.snapshot.nav);
  const [seed, setSeed] = useState(1);
  const [search, setSearch] = useState("");
  const [selection, setSelection] = useState<Selection>(EMPTY);
  const [focusIndex, setFocusIndex] = useState<number | null>(null);
  const [focusOpen, setFocusOpen] = useState(boot.snapshot.focusOpen);
  const [pendingKey, setPendingKey] = useState<string | null>(boot.snapshot.focusKey);
  const [status, setStatus] = useState<Status | null>(null);
  const [trackedJobs, setTrackedJobs] = useState<TrackedJob[]>([]);
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const [started, setStarted] = useState(boot.restored);
  const [summary, setSummary] = useState({ count: 0, bytes: 0 });
  const [settingsAnchor, setSettingsAnchor] = useState<string | null>(null);

  const [tags, setTags] = useState<Tag[]>([]);
  const [pinnedTags, setPinnedTags] = useState<PinnedTag[]>([]);
  const [savedViews, setSavedViews] = useState<SavedView[]>([]);
  const [activeTagIds, setActiveTagIds] = useState<Set<number>>(new Set());
  const [someTagIds, setSomeTagIds] = useState<Set<number>>(new Set());
  const [tagPickerOpen, setTagPickerOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastInfo[]>([]);
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);
  const [clipboard, setClipboard] = useState<{ mode: "cut" | "copy"; targets: Targets } | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; kind: "item" | "background" } | null>(null);

  const [singleRename, setSingleRename] = useState<{ id: number; name: string; kind: "media" | "folder" } | null>(null);
  const [batchRename, setBatchRename] = useState<number[] | null>(null);
  const [moveTargets, setMoveTargets] = useState<Targets | null>(null);
  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [importEnabled, setImportEnabled] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [dropping, setDropping] = useState(false);
  const nextUploadId = useRef(0);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [tagBrowserOpen, setTagBrowserOpen] = useState(false);
  const [cheatOpen, setCheatOpen] = useState(false);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [duplicateUploads, setDuplicateUploads] = useState<{
    folderId: number;
    batchId: string | null;
    duplicates: DuplicateUpload[];
  } | null>(null);
  const [openProject, setOpenProject] = useState<{ id: number; name: string } | null>(boot.snapshot.openProject);

  const layout = useRef<GridLayout>({ columns: 1, tileWidth: 1, rowHeight: 1 });
  const rubberBase = useRef<Selection | null>(null);
  const video = useRef<HTMLVideoElement | null>(null);
  const searchInput = useRef<HTMLInputElement | null>(null);
  const dragged = useRef<Promise<Targets> | null>(null);
  const generation = useRef(-1);
  const [historyStack] = useState(() => new NavHistoryStack(boot.snapshot));

  useEffect(() => {
    window.history.replaceState(historyStack.current(), "");

    const onPopState = (event: PopStateEvent) => {
      if (!isHistoryEntry(event.state)) return;
      const entry = historyStack.syncToPopped(event.state);
      setNav(entry.nav);
      setOpenProject(entry.openProject);
      setSelection(EMPTY);
      setFocusIndex(null);
      setFocusOpen(entry.focusOpen);
      setPendingKey(entry.focusKey);
      setMenu(null);
      setTagPickerOpen(false);
      setCheatOpen(false);
      if (entry.nav.view !== "settings") setSettingsAnchor(null);
    };

    window.addEventListener("popstate", onPopState);
    return () => {
      window.removeEventListener("popstate", onPopState);
    };
  }, [historyStack]);

  const loadTagsAndViews = useCallback(() => {
    void getJson<{ tags: Tag[] }>("/api/tags").then((r) => {
      setTags(r.tags);
    });
    void getJson<{ pinned: PinnedTag[] }>("/api/tags/pinned").then((r) => {
      setPinnedTags(r.pinned);
    });
    void getJson<{ views: SavedView[] }>("/api/saved-views").then((r) => {
      setSavedViews(r.views);
    });
  }, []);

  const checkHistory = useCallback(() => {
    void getJson<{ batches: ActionBatch[] }>("/api/actions/history").then((res) => {
      setCanUndo(res.batches.some((b) => !b.undone));
      setCanRedo(res.batches.some((b) => b.undone));
    });
  }, []);

  useEffect(() => {
    void getJson<Settings>("/api/settings").then(setSettings);
    void getJson<{ enabled: boolean }>("/api/imports").then((r) => {
      setImportEnabled(r.enabled);
    });
    loadTagsAndViews();
    checkHistory();
  }, [loadTagsAndViews, checkHistory]);

  const updateSettings = useCallback((changes: Partial<Settings>) => {
    setSettings((current) => (current ? { ...current, ...changes } : current));
    void send<Settings>("PUT", "/api/settings", changes).catch(() => undefined);
  }, []);

  const inLibrary = isLibraryView(nav.view);
  const browseView: View = isLibraryView(nav.view) ? nav.view : "all";
  const effectiveSearch = search.trim() || undefined;

  const query: BrowseParams = useMemo(
    () => ({
      view: browseView,
      folder_id: nav.folderId,
      flat: nav.flat,
      sort: settings?.sort_field ?? "name",
      desc: settings?.sort_desc ?? false,
      seed,
      search: effectiveSearch,
    }),
    [browseView, nav.folderId, nav.flat, settings?.sort_field, settings?.sort_desc, seed, effectiveSearch],
  );

  const list = useMemo(() => new PagedList(query), [query]);
  const version = useSyncExternalStore(list.subscribe, list.getVersion);

  useEffect(() => {
    if (!started) return;
    void list.load();
    return () => {
      list.dispose();
    };
  }, [list, started]);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const next = await getJson<Status>("/api/status");
        if (cancelled) return;
        setStatus(next);
        setTrackedJobs((prev) => withResumed(prev, next.active_jobs ?? []));
        if (generation.current !== -1 && next.generation !== generation.current) {
          list.refresh();
          void getJson<DriveStatus>("/api/drive").then((d) => {
            if (!cancelled) setDrive(d);
          });
        }
        generation.current = next.generation;
      } catch {
        return;
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), STATUS_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [list]);

  const pendingIndex = pendingKey !== null && version >= 0 ? list.indexOfKey(pendingKey) : null;
  const usePending = focusIndex === null && pendingKey !== null && pendingIndex !== null;
  const activeFocus = usePending ? pendingIndex : focusIndex;
  const activeSelection = usePending && selection === EMPTY ? selectOnly(pendingKey, pendingIndex) : selection;

  const focusItem = activeFocus !== null ? list.item(activeFocus) : undefined;
  // Recomputes on render; `version` from the list store already triggers re-render when pages load.
  const focusMediaIdxs = mediaIndices(
    Array.from({ length: list.total }, (_, i) => list.item(i)),
    list.total,
  );
  const focusMediaPos = activeFocus !== null ? mediaPosition(focusMediaIdxs, activeFocus) : { n: 0, m: 0 };
  useEffect(() => {
    remembered = { nav, focusKey: focusItem?.key ?? null, focusOpen };
  }, [nav, focusItem, focusOpen]);

  const hasSelection = activeSelection.all || activeSelection.keys.size > 0 || activeFocus !== null;

  const refreshAfterAction = useCallback(() => {
    list.refresh();
    checkHistory();
  }, [list, checkHistory]);

  const addToast = useCallback(
    (message: string, undoBatchId?: string | null) => {
      const id = `${String(Date.now())}-${String(Math.random())}`;
      const onUndo = undoBatchId
        ? () => {
            void send<UndoResult>("POST", "/api/actions/undo", { batch_id: undoBatchId }).then((res) => {
              setToasts((prev) => [
                ...prev.filter((t) => t.id !== id),
                { id: `${id}-undone`, message: undoMessage("Undone", "Already undone", res) },
              ]);
              refreshAfterAction();
            });
          }
        : undefined;
      setToasts((prev) => [...prev, { id, message, undoBatchId: undoBatchId ?? undefined, onUndo }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id && t.id !== `${id}-undone`));
      }, TOAST_MS);
    },
    [refreshAfterAction],
  );

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const resolveSelection = useCallback(
    async (sel: Selection): Promise<Targets> => {
      if (sel.all) {
        return send<Targets>("POST", "/api/selection/resolve", { view: query, all: true, keys: [...sel.keys] });
      }
      if (sel.keys.size > 0) return targetsOfKeys(sel.keys);
      return NO_TARGETS;
    },
    [query],
  );

  const resolveTargets = useCallback(async (): Promise<Targets> => {
    const fromSelection = await resolveSelection(activeSelection);
    if (size(fromSelection) > 0 || activeSelection.all) return fromSelection;
    if (activeFocus !== null) {
      const it = list.item(activeFocus);
      if (it) return targetsOfKeys([it.key]);
    }
    return NO_TARGETS;
  }, [resolveSelection, activeSelection, activeFocus, list]);

  useEffect(() => {
    if (!hasSelection) {
      queueMicrotask(() => {
        setActiveTagIds(new Set());
        setSomeTagIds(new Set());
      });
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void resolveTargets()
        .then((t) =>
          size(t) > 0
            ? send<{ all: number[]; some: number[] }>("POST", "/api/tags/state", {
                media_ids: t.media_ids,
                folder_ids: t.folder_ids,
              })
            : { all: [], some: [] },
        )
        .then((state) => {
          if (cancelled) return;
          setActiveTagIds(new Set(state.all));
          setSomeTagIds(new Set(state.some));
        })
        .catch(() => undefined);
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [hasSelection, resolveTargets, version]);

  useEffect(() => {
    if (!hasSelection) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void send<{ count: number; bytes: number }>("POST", "/api/selection/summary", {
        view: query,
        all: activeSelection.all,
        keys: [...activeSelection.keys],
      })
        .then((s) => {
          if (!cancelled) setSummary(s);
        })
        .catch(() => undefined);
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [activeSelection, hasSelection, query, version]);

  const pushHistory = useCallback(
    (snapshot: NavSnapshot) => {
      const { entry, pushed } = historyStack.push(snapshot);
      if (pushed) {
        window.history.pushState(entry, "");
      } else {
        window.history.replaceState(entry, "");
      }
    },
    [historyStack],
  );

  const replaceHistory = useCallback(
    (snapshot: NavSnapshot) => {
      const entry = historyStack.replace(snapshot);
      window.history.replaceState(entry, "");
    },
    [historyStack],
  );

  useEffect(() => {
    void getJson<DriveStatus>("/api/drive")
      .then((d) => {
        setDrive(d);
      })
      .catch(() => undefined)
      .finally(() => {
        setStarted(true);
      });
  }, []);

  const navigate = useCallback(
    (
      next: Nav,
      focusKey: string | null = null,
      keepFocusOpen = false,
      nextProject: { id: number; name: string } | null = openProject,
    ) => {
      pushHistory({ nav: next, focusOpen: keepFocusOpen, focusKey, openProject: nextProject });
      setNav(next);
      setSelection(EMPTY);
      setFocusIndex(null);
      setFocusOpen(keepFocusOpen);
      setPendingKey(focusKey);
      setMenu(null);
      setTagPickerOpen(false);
      setCheatOpen(false);
      if (next.view !== "settings") setSettingsAnchor(null);
    },
    [openProject, pushHistory],
  );

  const goBack = useCallback(() => {
    if (historyStack.canGoBack()) {
      window.history.back();
    }
  }, [historyStack]);

  const goForward = useCallback(() => {
    if (historyStack.canGoForward()) {
      window.history.forward();
    }
  }, [historyStack]);

  const closeFocus = useCallback(() => {
    const prev = historyStack.previous();
    if (focusOpen && prev && !prev.focusOpen && sameNav(prev.nav, nav)) {
      window.history.back();
      return;
    }
    setFocusOpen(false);
    pushHistory({ nav, focusOpen: false, focusKey: focusItem?.key ?? null, openProject });
  }, [historyStack, focusOpen, nav, focusItem?.key, openProject, pushHistory]);

  const openIndex = useCallback(
    (index: number) => {
      const item = list.item(index);
      if (!item) return;
      if (item.kind === "folder") {
        if (item.unavailable) return;
        navigate({ view: "folder", folderId: item.id, flat: false });
        return;
      }
      if (item.type === "zip") {
        navigate({
          view: "zip",
          folderId: item.folder_id,
          flat: false,
          zipMediaId: item.id,
          zipSubpath: "",
          zipEntryPath: null,
        });
        return;
      }
      replaceHistory({ nav, focusOpen: false, focusKey: item.key, openProject });
      setFocusIndex(index);
      setSelection(selectOnly(item.key, index));
      setFocusOpen(true);
      pushHistory({ nav, focusOpen: true, focusKey: item.key, openProject });
    },
    [list, navigate, nav, openProject, pushHistory, replaceHistory],
  );

  const onItemClick = useCallback(
    (index: number, item: Item, event: React.MouseEvent) => {
      const additive = event.metaKey || event.ctrlKey;
      setFocusIndex(index);
      setMenu(null);
      if (event.shiftKey && activeSelection.anchor !== null) {
        const [a, b] = rangeBounds(activeSelection.anchor, index);
        void list.keys(a, b).then((keys) => {
          setSelection((s) => selectRange(s, keys, additive));
        });
      } else if (additive) {
        setSelection((s) => toggle(s, item.key, index));
      } else {
        setSelection(selectOnly(item.key, index));
      }
    },
    [list, activeSelection.anchor],
  );

  const onItemMenu = useCallback(
    (index: number, item: Item, event: React.MouseEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (!isSelected(activeSelection, item.key)) {
        setFocusIndex(index);
        setSelection(selectOnly(item.key, index));
      }
      setMenu({ x: event.clientX, y: event.clientY, kind: "item" });
    },
    [activeSelection],
  );

  const onRubberBand = useCallback((band: RubberBand) => {
    setSelection((current) => {
      rubberBase.current ??= band.additive ? current : EMPTY;
      const next = band.additive ? union(rubberBase.current, band.keys) : selectRange(EMPTY, band.keys, false);
      if (band.done) rubberBase.current = null;
      return next;
    });
  }, []);

  const onLayout = useCallback((next: GridLayout) => {
    layout.current = next;
  }, []);

  const parentNav = useCallback((): { nav: Nav; key: string } | null => {
    if (nav.view !== "folder" || nav.folderId === null) return null;
    const crumbs = list.breadcrumb;
    const parent = crumbs[crumbs.length - 2];
    const key = `f:${String(nav.folderId)}`;
    if (parent) return { nav: { view: "folder", folderId: parent.id, flat: false }, key };
    return { nav: HOME, key };
  }, [nav, list]);

  const jumpFolder = useCallback(
    async (direction: 1 | -1) => {
      if (activeFocus === null) return;
      const start = await list.itemAt(activeFocus);
      if (start?.kind !== "media") return;
      let i = activeFocus;
      let other: number | null = null;
      while (i + direction >= 0 && i + direction < list.total) {
        i += direction;
        const it = await list.itemAt(i);
        if (it?.kind === "media" && it.folder_id !== start.folder_id) {
          other = it.folder_id;
          break;
        }
      }
      if (other === null) return;
      if (direction === -1) {
        while (i > 0) {
          const prev = await list.itemAt(i - 1);
          if (prev?.kind !== "media" || prev.folder_id !== other) break;
          i--;
        }
      }
      const target = list.item(i);
      if (target) {
        setFocusIndex(i);
        setSelection(selectOnly(target.key, i));
      }
    },
    [activeFocus, list],
  );

  const focusAt = useCallback(
    (next: number) => {
      setFocusIndex(next);
      const it = list.item(next);
      if (it) {
        setSelection(selectOnly(it.key, next));
        replaceHistory({ nav, focusOpen: true, focusKey: it.key, openProject });
      }
    },
    [list, nav, openProject, replaceHistory],
  );

  const stepFocusMedia = useCallback(
    (dir: -1 | 1) => {
      if (activeFocus === null) return;
      let idxs = focusMediaIdxs;
      if (idxs.length === 0 || !idxs.includes(activeFocus)) {
        // Prefer a sync walk of loaded pages; fall back to adjacent list index scan.
        const built: number[] = [];
        for (let i = 0; i < list.total; i++) {
          if (isFocusableMedia(list.item(i))) built.push(i);
        }
        idxs = built.length > 0 ? built : focusMediaIdxs;
      }
      const next = stepMedia(idxs, activeFocus, dir);
      if (next !== null) focusAt(next);
    },
    [activeFocus, focusAt, focusMediaIdxs, list],
  );

  const focusUpDown = useCallback(
    async (direction: "up" | "down") => {
      const flatView = nav.view === "all" || nav.view === "recent" || nav.view === "important" || nav.flat;
      if (flatView) {
        await jumpFolder(direction === "down" ? 1 : -1);
        return;
      }
      if (direction === "down") {
        const item = activeFocus !== null ? list.item(activeFocus) : undefined;
        if (item?.kind === "folder" && !item.unavailable) {
          navigate({ view: "folder", folderId: item.id, flat: false }, null, true);
          setFocusIndex(0);
        } else if (item?.kind === "media" && item.type === "zip") {
          navigate({ view: "zip", folderId: item.folder_id, flat: false, zipMediaId: item.id, zipSubpath: "" });
        }
        return;
      }
      const up = parentNav();
      if (up) navigate(up.nav, up.key, up.nav.view === "folder");
    },
    [nav, activeFocus, list, navigate, parentNav, jumpFolder],
  );

  const advances = useCallback(
    (kind: "trash" | "move" | "tag") => {
      if (!settings?.auto_advance) return false;
      if (kind === "trash") return settings.auto_advance_trash;
      return kind === "move" ? settings.auto_advance_move : settings.auto_advance_tag;
    },
    [settings],
  );

  const advanceTag = useCallback(() => {
    if (!advances("tag") || activeFocus === null) return;
    const next = stepMedia(focusMediaIdxs, activeFocus, 1);
    if (next === null) return;
    focusAt(next);
  }, [advances, activeFocus, focusAt, focusMediaIdxs]);

  const survivorAfterRemoval = useCallback((): string | null => {
    if (activeFocus === null) return null;
    for (const i of [activeFocus + 1, activeFocus + 2, activeFocus - 1]) {
      const it = i >= 0 && i < list.total ? list.item(i) : undefined;
      if (it && !isSelected(activeSelection, it.key)) return it.key;
    }
    return null;
  }, [activeFocus, activeSelection, list]);

  const advanceTo = useCallback((key: string | null) => {
    setSelection(EMPTY);
    setFocusIndex(null);
    setPendingKey(key);
  }, []);

  const onBackgroundMenu = useCallback(
    (event: React.MouseEvent) => {
      event.preventDefault();
      advanceTo(null);
      setMenu({ x: event.clientX, y: event.clientY, kind: "background" });
    },
    [advanceTo],
  );

  const run = useCallback(
    async (work: () => Promise<void>, failure: string) => {
      try {
        await work();
      } catch (err: unknown) {
        addToast(errorText(err, failure));
      }
      refreshAfterAction();
    },
    [addToast, refreshAfterAction],
  );

  const trackJob = useCallback((jobId: string, onFinish?: (job: BatchJob) => void) => {
    setTrackedJobs((prev) => (prev.some((t) => t.id === jobId) ? prev : [...prev, { id: jobId, onFinish }]));
  }, []);

  const onCancelJob = useCallback((jobId: string) => {
    void send<BatchJob>("POST", `/api/jobs/${jobId}/cancel`).catch(() => undefined);
  }, []);

  useEffect(() => {
    const active = status?.active_jobs ?? [];
    const activeSet = new Set(active.map((j) => j.id));
    const finished = trackedJobs.filter((t) => !activeSet.has(t.id));
    if (finished.length === 0) return;
    let cancelled = false;
    for (const { id, onFinish } of finished) {
      void getJson<BatchJob>(`/api/jobs/${id}`)
        .then((job) => {
          if (cancelled || job.status === "queued" || job.status === "running") return;
          setTrackedJobs((prev) => prev.filter((t) => t.id !== id));
          list.refresh();
          checkHistory();
          loadTagsAndViews();
          if (onFinish) {
            onFinish(job);
          } else if (job.kind === "import") {
            const { messages, undoable } = importMessages(job);
            messages.forEach((message, i) => {
              addToast(message, undoable && i === 0 ? job.batch_id : undefined);
            });
          } else if (job.status === "completed") {
            addToast(`${job.label} finished`, job.batch_id);
          } else if (job.status === "cancelled") {
            addToast(
              job.done > 0 ? `${job.label} cancelled (${String(job.done)}/${String(job.total)} done)` : `${job.label} cancelled`,
              job.done > 0 ? job.batch_id : undefined,
            );
          } else {
            addToast(`${job.label} failed: ${job.error ?? "error"}`);
          }
        })
        .catch(() => {
          if (!cancelled) setTrackedJobs((prev) => prev.filter((t) => t.id !== id));
        });
    }
    return () => {
      cancelled = true;
    };
  }, [status?.active_jobs, trackedJobs, list, checkHistory, loadTagsAndViews, addToast]);

  const toggleImportant = useCallback(
    async (targets?: Targets, nextImportant?: boolean) => {
      const t = targets ?? (await resolveTargets());
      if (size(t) === 0) return;
      const important = resolveNextImportant(t, targets !== undefined, nextImportant, focusItem, (key) => {
        const idx = list.indexOfKey(key);
        return idx !== null ? list.item(idx) : undefined;
      });
      await run(async () => {
        const batches: (string | null)[] = [];
        let queued = false;
        if (t.media_ids.length > 0) {
          const r = await send<{ batch_id: string | null; queued?: boolean; job?: BatchJob }>(
            "POST",
            "/api/media/important/bulk",
            {
              media_ids: t.media_ids,
              important,
            },
          );
          if (r.queued && r.job) {
            trackJob(r.job.id);
            queued = true;
          } else {
            batches.push(r.batch_id);
          }
        }
        if (t.folder_ids.length > 0) {
          const r = await send<{ batch_id: string | null; queued?: boolean; job?: BatchJob }>(
            "POST",
            "/api/folders/important",
            {
              folder_ids: t.folder_ids,
              important,
            },
          );
          if (r.queued && r.job) {
            trackJob(r.job.id);
            queued = true;
          } else {
            batches.push(r.batch_id);
          }
        }
        const batch = batches.filter((b): b is string => b !== null).pop();
        if (batch) addToast(important ? `Added ${plural(size(t), "item")} to favorites` : "Removed from favorites", batch);
        else if (queued) addToast("Updating favorites in background…");
      }, "Couldn't change favorites");
    },
    [resolveTargets, focusItem, list, run, addToast, trackJob],
  );

  const toggleTag = useCallback(
    async (tagId: number, mediaId?: number) => {
      const t = mediaId !== undefined ? { media_ids: [mediaId], folder_ids: [] } : await resolveTargets();
      if (size(t) === 0) return;
      await run(async () => {
        const res = await send<{ action: "assigned" | "removed"; batch_id: string | null; queued?: boolean; job?: BatchJob }>(
          "POST",
          "/api/tags/bulk",
          {
            media_ids: t.media_ids,
            folder_ids: t.folder_ids,
            tag_id: tagId,
          },
        );
        const name = tags.find((tag) => tag.id === tagId)?.name ?? "tag";
        if (res.queued && res.job) {
          trackJob(res.job.id);
          addToast(`${res.job.label} in background…`);
        } else if (res.batch_id) {
          addToast(`${res.action === "assigned" ? "Tagged" : "Untagged"} ${name}`, res.batch_id);
        }
        if (res.action === "assigned") advanceTag();
      }, "Couldn't change tags");
      loadTagsAndViews();
    },
    [resolveTargets, run, tags, addToast, advanceTag, loadTagsAndViews, trackJob],
  );

  const trashTargets = useCallback(
    async (t: Targets) => {
      const survivor = survivorAfterRemoval();
      await run(async () => {
        const res = await send<{ batch_id: string; trashed_count: number; queued?: boolean; job?: BatchJob }>(
          "POST",
          "/api/actions/trash",
          t,
        );
        if (res.queued && res.job) {
          trackJob(res.job.id);
          addToast(`${res.job.label} in background…`);
        } else {
          addToast(`Moved ${plural(res.trashed_count, "item")} to trash`, res.batch_id);
        }
        advanceTo(advances("trash") ? survivor : null);
      }, "Trash failed");
    },
    [survivorAfterRemoval, run, addToast, advanceTo, advances, trackJob],
  );

  const trashSelected = useCallback(async () => {
    const t = await resolveTargets();
    const n = size(t);
    if (n === 0) return;
    if (n < CONFIRM_TRASH_AT) {
      await trashTargets(t);
      return;
    }
    setConfirm({
      title: "Move to trash?",
      message: `${plural(n, "item")} will move to trash. You can undo this until you quit.`,
      confirmLabel: "Move to trash",
      danger: true,
      onConfirm: () => void trashTargets(t),
    });
  }, [resolveTargets, trashTargets]);

  const inArchive =
    (nav.view === "folder" || nav.view === "archive") &&
    drive?.archive_folder_id != null &&
    list.breadcrumb.some((crumb) => crumb.id === drive.archive_folder_id);
  const canArchive = Boolean(drive?.connected) && drive?.root_folder_id != null && !inArchive;

  const archiveSelected = useCallback(async () => {
    if (!canArchive) return;
    const t = await resolveTargets();
    if (size(t) === 0) return;
    const survivor = survivorAfterRemoval();
    await run(async () => {
      const res = await send<{ batch_id: string; count: number; failed?: string[]; queued?: boolean; job?: BatchJob }>(
        "POST",
        "/api/actions/archive",
        t,
      );
      if (res.queued && res.job) {
        trackJob(res.job.id);
        addToast(`${res.job.label} in background…`);
      } else {
        addToast(`Archived ${plural(res.count, "item")}`, res.batch_id);
        for (const name of res.failed ?? []) addToast(`Couldn't archive ${name}`);
      }
      advanceTo(advances("trash") ? survivor : null);
    }, "Archive failed");
  }, [canArchive, resolveTargets, survivorAfterRemoval, run, trackJob, addToast, advanceTo, advances]);

  const downloadSelected = useCallback(async () => {
    const t = await resolveTargets();
    if (size(t) === 0) return;
    await run(async () => {
      const res = await send<{ url: string; name: string; count: number }>("POST", "/api/downloads", t);
      const link = document.createElement("a");
      link.href = res.url;
      link.download = res.name;
      link.click();
      addToast(res.count === 1 ? `Downloading ${res.name}` : `Downloading ${plural(res.count, "file")} as ${res.name}`);
    }, "Download failed");
  }, [resolveTargets, run, addToast]);

  const onRename = useCallback(async () => {
    const t = await resolveTargets();
    const only = t.media_ids.length + t.folder_ids.length === 1;
    if (only) {
      const kind = t.media_ids.length === 1 ? "media" : "folder";
      const id = kind === "media" ? t.media_ids[0] : t.folder_ids[0];
      const key = `${kind === "media" ? "m" : "f"}:${String(id)}`;
      const index = list.indexOfKey(key);
      const name = (index !== null ? list.item(index)?.name : undefined) ?? "";
      if (id !== undefined) setSingleRename({ id, kind, name });
    } else if (t.media_ids.length > 1) {
      setBatchRename(t.media_ids);
    }
  }, [resolveTargets, list]);

  const onMove = useCallback(async () => {
    const t = await resolveTargets();
    if (size(t) > 0) setMoveTargets(t);
  }, [resolveTargets]);

  const rememberTarget = useCallback(
    (folderId: number) => {
      const recent = [folderId, ...(settings?.recent_move_targets ?? []).filter((id) => id !== folderId)];
      updateSettings({ recent_move_targets: recent.slice(0, RECENT_TARGETS) });
    },
    [settings, updateSettings],
  );

  const place = useCallback(
    async (t: Targets, folderId: number, copy: boolean) => {
      if (size(t) === 0) return;
      const survivor = survivorAfterRemoval();
      await run(async () => {
        const body = { ...t, target_folder_id: folderId };
        if (copy) {
          const res = await send<{ batch_id: string; copied_count: number; queued?: boolean; job?: BatchJob }>(
            "POST",
            "/api/actions/copy",
            body,
          );
          if (res.queued && res.job) {
            trackJob(res.job.id);
            addToast(`${res.job.label} in background…`);
          } else {
            addToast(`Copied ${plural(res.copied_count, "item")}`, res.batch_id);
          }
        } else {
          const res = await send<{ batch_id: string; moved_count: number; queued?: boolean; job?: BatchJob }>(
            "POST",
            "/api/actions/move",
            body,
          );
          if (res.queued && res.job) {
            trackJob(res.job.id);
            addToast(`${res.job.label} in background…`);
          } else {
            addToast(`Moved ${plural(res.moved_count, "item")}`, res.batch_id);
          }
          if (nav.view === "folder" && nav.folderId !== folderId && !nav.flat) {
            advanceTo(advances("move") ? survivor : null);
          }
        }
        rememberTarget(folderId);
      }, copy ? "Copy failed" : "Move failed");
    },
    [survivorAfterRemoval, run, addToast, nav, advanceTo, advances, rememberTarget, trackJob],
  );

  const toClipboard = useCallback(
    async (mode: "cut" | "copy") => {
      const t = await resolveTargets();
      if (size(t) === 0) return;
      setClipboard({ mode, targets: t });
      addToast(`${mode === "cut" ? "Cut" : "Copied"} ${plural(size(t), "item")}. Open a folder and paste.`);
    },
    [resolveTargets, addToast],
  );

  const paste = useCallback(async () => {
    if (!clipboard) return;
    if (nav.view !== "folder" || nav.folderId === null) {
      addToast("Open a folder to paste into");
      return;
    }
    await place(clipboard.targets, nav.folderId, clipboard.mode === "copy");
    if (clipboard.mode === "cut") setClipboard(null);
  }, [clipboard, nav, place, addToast]);

  const onDragItem = useCallback(
    (index: number, item: Item, event: React.DragEvent) => {
      const sel = isSelected(activeSelection, item.key) ? activeSelection : selectOnly(item.key, index);
      if (sel !== activeSelection) {
        setFocusIndex(index);
        setSelection(sel);
      }
      dragged.current = resolveSelection(sel);
      event.dataTransfer.setData(DRAG_TYPE, item.key);
      event.dataTransfer.effectAllowed = "copyMove";
    },
    [activeSelection, resolveSelection],
  );

  const onDropOnFolder = useCallback(
    (folderId: number, copy: boolean) => {
      const pending = dragged.current;
      dragged.current = null;
      if (pending) void pending.then((t) => place(t, folderId, copy));
    },
    [place],
  );

  const [uploads, setUploads] = useState<ActiveUpload[]>([]);
  const uploading = uploads.length > 0;

  useEffect(() => {
    if (!uploading) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
    };
  }, [uploading]);

  const uploadInto = useCallback(
    async (folderId: number, files: File[], allowDuplicates = false, batchId: string | null = null) => {
      if (files.length === 0) return;
      addToast(`Uploading ${plural(files.length, "file")}…`);
      const id = nextUploadId.current++;
      const abort = new AbortController();
      const cancel = () => {
        abort.abort();
      };
      const summary = await uploadFiles(folderId, files, {
        allowDuplicates,
        batchId,
        signal: abort.signal,
        onProgress: (progress) => {
          setUploads((prev) => [...prev.filter((u) => u.id !== id), { id, progress, cancel }].sort((a, b) => a.id - b.id));
        },
        onUploaded: refreshAfterAction,
      });
      setUploads((prev) => prev.filter((u) => u.id !== id));
      if (summary.uploaded.length > 0) addToast(`Uploaded ${plural(summary.uploaded.length, "file")}`, summary.batchId);
      if (summary.cancelled) addToast("Upload cancelled");
      for (const failure of summary.failed) addToast(`${failure.name} wasn't uploaded: ${failure.reason}`);
      if (summary.duplicates.length > 0) {
        setDuplicateUploads({ folderId, batchId: summary.batchId, duplicates: summary.duplicates });
      }
      refreshAfterAction();
    },
    [addToast, refreshAfterAction],
  );

  const onImportStarted = useCallback(
    (job: BatchJob) => {
      addToast(`${job.label}…`);
      trackJob(job.id);
    },
    [addToast, trackJob],
  );

  const onDropFiles = useCallback(
    (folderId: number, files: File[]) => {
      void uploadInto(folderId, files);
    },
    [uploadInto],
  );

  const onProject = useCallback(async () => {
    const t = await resolveTargets();
    if (t.media_ids.length === 0) {
      navigate({ view: "projects", folderId: null, flat: false });
      return;
    }
    let target = openProject;
    if (!target) {
      try {
        const list = await getJson<{ id: number; name: string }[]>("/api/projects");
        const first = list[0];
        if (first) {
          target = { id: first.id, name: first.name };
          setOpenProject(target);
        } else {
          const created = await send<{ id: number; name: string }>("POST", "/api/projects", { name: "Untitled Video" });
          target = { id: created.id, name: created.name };
          setOpenProject(target);
        }
      } catch {
        addToast("Failed to find or create project");
        return;
      }
    }
    try {
      await send("POST", `/api/projects/${String(target.id)}/add-media`, { media_ids: t.media_ids });
      addToast(`Added ${plural(t.media_ids.length, "item")} to ${target.name}`);
    } catch (err) {
      addToast(err instanceof ApiError && err.status === 422 ? err.message : "Failed to add media to project");
    }
  }, [resolveTargets, openProject, navigate, addToast]);

  const lookupKey = (key: string) =>
    list.item(list.indexOfKey(key) ?? -1) ?? (focusItem?.key === key ? focusItem : undefined);
  const selectedOfType = (type: MediaItem["type"]) =>
    activeSelection.all
      ? onlyOfType(
          (function* () {
            for (let i = 0; i < list.total; i++) yield list.item(i);
          })(),
          type,
        )
      : activeSelection.keys.size > 0
        ? onlyOfType(Array.from(activeSelection.keys, lookupKey), type)
        : onlyOfType(focusItem ? [focusItem] : [], type);
  const extractZips = selectedOfType("zip");
  const canExtract = extractZips.length > 0;
  const selectedPdfs = selectedOfType("pdf");
  const canSplitPdfs = selectedPdfs.length > 0;

  const finishExtract = useCallback(
    (job: BatchJob, zips: MediaItem[], archive: boolean) => {
      if (job.status === "failed") {
        addToast(`${job.label} failed: ${job.error ?? "error"}`);
        return;
      }
      const result =
        job.result && "extracted" in job.result ? job.result : { extracted: [], failed: [], archive_failed: [] };
      const files = result.extracted.reduce((sum, e) => sum + e.files, 0);
      const [first] = result.extracted;
      const archivedNote = archive && result.archive_failed.length === 0 ? " and archived the zip" : "";
      if (first && result.extracted.length === 1 && zips.length === 1) {
        addToast(`Extracted ${plural(files, "file")} into ${first.folder_name}${archivedNote}`, job.batch_id);
      } else if (first) {
        addToast(
          `Extracted ${plural(files, "file")} from ${plural(result.extracted.length, "archive")}${archive && result.archive_failed.length === 0 ? " and archived them" : ""}`,
          job.batch_id,
        );
      }
      if (job.status === "cancelled") addToast(`${job.label} cancelled`);
      for (const failure of result.failed) addToast(failure);
      for (const name of result.archive_failed) addToast(`Couldn't archive ${name}`);
      if (archive || job.status === "cancelled") return;
      const done = new Set(result.extracted.map((e) => e.media_id));
      const extracted = zips.filter((z) => done.has(z.id));
      const [only] = extracted;
      if (!only) return;
      setConfirm({
        title: extracted.length === 1 ? "Move archive to trash?" : "Move archives to trash?",
        message:
          extracted.length === 1
            ? `Extraction of ${only.name} is complete. Move the original zip archive to trash?`
            : `Extraction of ${plural(extracted.length, "archive")} is complete. Move the original zip archives to trash?`,
        confirmLabel: "Move to trash",
        onConfirm: () => void trashTargets({ media_ids: extracted.map((z) => z.id), folder_ids: [] }),
      });
    },
    [addToast, trashTargets],
  );

  const onExtract = useCallback(
    async (archive: boolean) => {
      const zips = extractZips;
      if (zips.length === 0 || (archive && !canArchive)) return;
      await run(async () => {
        const res = await send<{ job: BatchJob }>("POST", "/api/zip/extract", {
          media_ids: zips.map((z) => z.id),
          media_only: true,
          archive,
        });
        trackJob(res.job.id, (job) => {
          finishExtract(job, zips, archive);
        });
        addToast(`${res.job.label}…`);
      }, "Extraction failed");
    },
    [extractZips, canArchive, run, trackJob, finishExtract, addToast],
  );

  const onSplitPdfs = useCallback(
    async (archive: boolean) => {
      const pdfs = selectedPdfs;
      if (pdfs.length === 0 || (archive && !canArchive)) return;
      await run(async () => {
        const res = await send<{ job: BatchJob }>("POST", "/api/pdf/pages-to-images", {
          media_ids: pdfs.map((p) => p.id),
          archive,
        });
        trackJob(res.job.id, (job) => {
          if (job.status === "failed") {
            addToast(`${job.label} failed: ${job.error ?? "error"}`);
            return;
          }
          const result =
            job.result && "converted" in job.result ? job.result : { converted: [], failed: [], archive_failed: [] };
          const [only] = result.converted;
          const archivedNote = archive && result.archive_failed.length === 0 ? " and archived the pdf" : "";
          if (only && result.converted.length === 1) {
            addToast(`Saved ${plural(only.pages, "page")} as images in ${only.folder_name}${archivedNote}`, job.batch_id);
          } else if (only) {
            const pages = result.converted.reduce((sum, c) => sum + c.pages, 0);
            addToast(
              `Saved ${plural(pages, "page")} from ${plural(result.converted.length, "pdf")} as images${archive && result.archive_failed.length === 0 ? " and archived them" : ""}`,
              job.batch_id,
            );
          }
          if (job.status === "cancelled") addToast(`${job.label} cancelled`);
          for (const failure of result.failed) addToast(failure);
          for (const name of result.archive_failed) addToast(`Couldn't archive ${name}`);
        });
        addToast(`${res.job.label}…`);
      }, "Converting the pdf failed");
    },
    [selectedPdfs, canArchive, run, trackJob, addToast],
  );

  const handleUndo = useCallback(async () => {
    await run(async () => {
      addToast(undoMessage("Undone", "Nothing to undo", await send<UndoResult>("POST", "/api/actions/undo")));
    }, "Undo failed");
  }, [run, addToast]);

  const handleRedo = useCallback(async () => {
    await run(async () => {
      addToast(undoMessage("Redone", "Nothing to redo", await send<UndoResult>("POST", "/api/actions/redo")));
    }, "Redo failed");
  }, [run, addToast]);

  const handleUndoTo = useCallback(
    async (batchId: string) => {
      await run(async () => {
        const res = await send<{ results: UndoResult[] }>("POST", "/api/actions/undo-to", { batch_id: batchId });
        addToast(`Undid ${plural(res.results.length, "step")}`);
      }, "Undo failed");
    },
    [run, addToast],
  );

  const keymap = useMemo(() => resolveKeymap(settings?.hotkeys ?? {}), [settings?.hotkeys]);

  const lock = useCallback(() => {
    void send("POST", "/api/lock").finally(onLock);
  }, [onLock]);

  const perform = useCallback(
    (action: ActionId): boolean => {
      if (!settings) return false;
      const pinnedSlot = /^tag([1-9])$/.exec(action);
      if (pinnedSlot) {
        const slot = Number(pinnedSlot[1]);
        const pinned = pinnedTags.find((p) => p.slot === slot);
        if (pinned) void toggleTag(pinned.tag.id);
        return true;
      }
      const needsSelection = ["trash", "download", "rename", "move", "important", "cut", "copy"].includes(action);
      if (needsSelection && !hasSelection) return false;
      switch (action) {
        case "undo":
          void handleUndo();
          return true;
        case "redo":
          void handleRedo();
          return true;
        case "trash":
          void trashSelected();
          return true;
        case "archive":
          if (canArchive) {
            void archiveSelected();
            return true;
          }
          return false;
        case "download":
          void downloadSelected();
          return true;
        case "rename":
          void onRename();
          return true;
        case "move":
          void onMove();
          return true;
        case "tags":
          setTagPickerOpen((o) => !o);
          return true;
        case "important":
          void toggleImportant();
          return true;
        case "project":
          void onProject();
          return true;
        case "extract":
          if (canExtract) {
            void onExtract(false);
            return true;
          }
          return false;
        case "extractArchive":
          if (canExtract && canArchive) {
            void onExtract(true);
            return true;
          }
          return false;
        case "newFolder":
          setNewFolderOpen(true);
          return true;
        case "cut":
          void toClipboard("cut");
          return true;
        case "copy":
          void toClipboard("copy");
          return true;
        case "paste":
          void paste();
          return true;
        case "selectAll":
          setSelection((s) => selectAll(s));
          return true;
        case "search":
          setFocusOpen(false);
          searchInput.current?.focus();
          searchInput.current?.select();
          return true;
        case "cheatSheet":
          setCheatOpen((o) => !o);
          return true;
        case "autoAdvance":
          updateSettings({ auto_advance: !settings.auto_advance });
          addToast(settings.auto_advance ? "Auto-advance off" : "Auto-advance on");
          return true;
        case "toggleSidebar":
          updateSettings({ sidebar_visible: !settings.sidebar_visible });
          return true;
        case "toggleHotbar":
          updateSettings({ hotbar_visible: !settings.hotbar_visible });
          return true;
        case "toggleFilmstrip":
          if (!focusOpen) return false;
          updateSettings({ filmstrip_visible: !settings.filmstrip_visible });
          return true;
        case "toggleNeighbors":
          if (!focusOpen) return false;
          updateSettings({ focus_neighbors: !settings.focus_neighbors });
          return true;
        case "zoomIn":
        case "zoomOut":
          updateSettings({ thumb_size: zoomThumb(settings.thumb_size, action === "zoomIn" ? "in" : "out") });
          return true;
        case "zoomReset":
          updateSettings({ thumb_size: THUMB_DEFAULT });
          return true;
        case "lock":
          lock();
          return true;
        case "back":
          goBack();
          return true;
        case "forward":
          goForward();
          return true;
        default:
          return false;
      }
    },
    [
      settings,
      focusOpen,
      lock,
      pinnedTags,
      hasSelection,
      toggleTag,
      handleUndo,
      handleRedo,
      trashSelected,
      canArchive,
      archiveSelected,
      downloadSelected,
      onRename,
      onMove,
      toggleImportant,
      onProject,
      canExtract,
      onExtract,
      toClipboard,
      paste,
      updateSettings,
      addToast,
      goBack,
      goForward,
    ],
  );

  const modalOpen =
    singleRename !== null ||
    batchRename !== null ||
    moveTargets !== null ||
    newFolderOpen ||
    importOpen ||
    historyOpen ||
    tagBrowserOpen ||
    cheatOpen ||
    confirm !== null;

  useEffect(() => {
    if (!inLibrary || !settings) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && (modalOpen || menu || tagPickerOpen)) {
        setMenu(null);
        setTagPickerOpen(false);
        setCheatOpen(false);
        return;
      }
      if (isTyping(e.target) || modalOpen) return;
      const binding = bindingOf(e);
      const action = binding ? keymap.get(binding) : undefined;
      if (action && perform(action)) {
        e.preventDefault();
        setMenu(null);
        return;
      }

      if (focusOpen) {
        if (e.key === "Escape") {
          closeFocus();
        } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          stepFocusMedia(e.key === "ArrowLeft" ? -1 : 1);
        } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
          e.preventDefault();
          void focusUpDown(e.key === "ArrowUp" ? "up" : "down");
        } else if (e.key === " " && video.current) {
          e.preventDefault();
          if (video.current.paused) void video.current.play();
          else video.current.pause();
        }
        return;
      }

      const direction = ARROWS[e.key];
      if (direction && !e.altKey) {
        e.preventDefault();
        const columns = settings.view_mode === "grid" ? layout.current.columns : 1;
        const effective = settings.view_mode === "list" && (direction === "left" || direction === "right") ? null : direction;
        if (!effective) return;
        const next = step(activeFocus, effective, columns, list.total);
        if (next === null) return;
        setFocusIndex(next);
        list.ensure(next, next);
        void list.itemAt(next).then((it) => {
          if (!it) return;
          if (e.shiftKey && activeSelection.anchor !== null) {
            const [a, b] = rangeBounds(activeSelection.anchor, next);
            void list.keys(a, b).then((keys) => {
              setSelection((s) => selectRange(s, keys, false));
            });
          } else {
            setSelection(selectOnly(it.key, next));
          }
        });
        return;
      }

      if (e.key === "Enter" && activeFocus !== null) {
        e.preventDefault();
        openIndex(activeFocus);
      } else if (e.key === "Escape") {
        setSelection(EMPTY);
        setMenu(null);
      } else if (e.key === "Backspace" && count(activeSelection, list.total) === 0) {
        const up = parentNav();
        if (up) navigate(up.nav, up.key);
      }
    };

    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [
    inLibrary,
    settings,
    keymap,
    perform,
    modalOpen,
    menu,
    tagPickerOpen,
    focusOpen,
    activeFocus,
    list,
    activeSelection,
    openIndex,
    closeFocus,
    focusAt,
    stepFocusMedia,
    focusUpDown,
    parentNav,
    navigate,
  ]);

  const quit = useCallback(() => {
    if (!onQuit) return;
    void (async () => {
      let trashInfo: { count: number; bytes: number; host_trash: boolean };
      try {
        trashInfo = await getJson<{ count: number; bytes: number; host_trash: boolean }>("/api/trash/local");
      } catch {
        trashInfo = { count: 0, bytes: 0, host_trash: false };
      }
      if (trashInfo.count === 0) {
        onQuit(true);
        return;
      }
      const dest = trashInfo.host_trash ? "moved to your OS trash" : "permanently emptied";
      setConfirm({
        title: "Empty local trash and quit?",
        message: `${plural(trashInfo.count, "trashed local item")} (${formatBytes(trashInfo.bytes)}) will be ${dest} and undo history will be cleared. This cannot be undone.`,
        confirmLabel: "Quit & empty trash",
        danger: true,
        onConfirm: () => {
          onQuit(true);
        },
      });
    })();
  }, [onQuit]);

  const onVideo = useCallback((el: HTMLVideoElement | null) => {
    video.current = el;
  }, []);

  const unpin = useCallback(
    (tagId: number) => {
      void send("POST", "/api/tags/pinned", { tag_id: tagId, slot: null }).then(loadTagsAndViews);
    },
    [loadTagsAndViews],
  );

  const reorderPinned = useCallback(
    (tagId: number, slot: number) => {
      const from = pinnedTags.find((p) => p.tag.id === tagId)?.slot;
      const displaced = pinnedTags.find((p) => p.slot === slot);
      void (async () => {
        await send("POST", "/api/tags/pinned", { tag_id: tagId, slot });
        if (displaced && displaced.tag.id !== tagId && from !== undefined) {
          await send("POST", "/api/tags/pinned", { tag_id: displaced.tag.id, slot: from });
        }
        loadTagsAndViews();
      })();
    },
    [pinnedTags, loadTagsAndViews],
  );

  if (!settings) return <div className="blank" />;

  const rootFolderId = nav.view === "folder" ? (list.breadcrumb[0]?.id ?? null) : null;
  const total = list.total;
  const selectedCount = count(activeSelection, total);
  const showFocus = focusOpen && activeFocus !== null && inLibrary;
  const appClass = settings.sidebar_visible ? "app" : "app no-sidebar";
  const empty = list.loaded && total === 0;
  const canPaste = clipboard !== null && (nav.view === "folder" || nav.view === "archive");
  const canNewFolder =
    (nav.view === "folder" || nav.view === "archive") && (nav.folderId != null || list.breadcrumb.length > 0);
  const newFolderParentId = nav.folderId ?? list.breadcrumb.at(-1)?.id ?? null;
  const dropProps = { onDragItem, onDropOnFolder, onDropFiles, dragType: DRAG_TYPE };
  const uploadFolderId = nav.view === "folder" ? nav.folderId : null;

  let main: React.ReactNode;
  if (nav.view === "settings") {
    main = (
      <SettingsPage
        settings={settings}
        onChange={updateSettings}
        anchor={settingsAnchor}
        importEnabled={importEnabled}
        onQuit={onQuit ? quit : null}
        onLock={lock}
        onTagsChanged={loadTagsAndViews}
      />
    );
  } else if (nav.view === "duplicates") {
    main = (
      <DuplicatesPage
        onNavigate={(n) => {
          navigate(n);
        }}
        onResolved={(msg, bid) => {
          addToast(msg, bid);
        }}
      />
    );
  } else if (nav.view === "trash") {
    main = <TrashPage onToast={addToast} />;
  } else if (nav.view === "projects") {
    main = (
      <ProjectsPage
        onNavigate={(n) => {
          navigate(n);
        }}
        onOpenProject={(pid, pname) => {
          const proj = { id: pid, name: pname ?? `Project #${String(pid)}` };
          setOpenProject(proj);
          navigate({ view: "project_editor", projectId: pid, folderId: null, flat: false }, null, false, proj);
        }}
        onToast={(msg, bid) => {
          addToast(msg, bid);
        }}
      />
    );
  } else if (nav.view === "project_editor" && nav.projectId) {
    main = (
      <ProjectEditor
        projectId={nav.projectId}
        onNavigate={(n) => {
          navigate(n);
        }}
        onRenamed={(name) => {
          setOpenProject((prev) => (prev && prev.id === nav.projectId ? { id: prev.id, name } : prev));
        }}
        onDeleted={() => {
          setOpenProject(null);
        }}
        onToast={(msg, bid) => {
          addToast(msg, bid);
        }}
      />
    );
  } else if (nav.view === "zip" && nav.zipMediaId) {
    main = (
      <ZipView
        key={nav.zipMediaId}
        mediaId={nav.zipMediaId}
        subpath={nav.zipSubpath ?? ""}
        entryPath={nav.zipEntryPath ?? null}
        thumbSize={settings.thumb_size}
        onSubpathChange={(nextSubpath) => {
          navigate({ ...nav, zipSubpath: nextSubpath, zipEntryPath: null });
        }}
        onEntryChange={(nextEntryPath) => {
          if (nextEntryPath === null) {
            const prev = historyStack.previous();
            if (prev && sameNav(prev.nav, { ...nav, zipEntryPath: null })) {
              window.history.back();
              return;
            }
            navigate({ ...nav, zipEntryPath: null });
          } else if (nav.zipEntryPath) {
            const nextNav = { ...nav, zipEntryPath: nextEntryPath };
            replaceHistory({ nav: nextNav, focusOpen: false, focusKey: null, openProject });
            setNav(nextNav);
          } else {
            navigate({ ...nav, zipEntryPath: nextEntryPath });
          }
        }}
        onExitToFolder={(targetFolderId) => {
          if (targetFolderId !== null) {
            navigate({ view: "folder", folderId: targetFolderId, flat: false });
          } else {
            navigate(HOME);
          }
        }}
        onExtracted={(msg) => {
          addToast(msg);
          list.refresh();
        }}
      />
    );
  } else if (showFocus) {
    main = (
      <div className="viewer">
        <ViewerBar
          position={
            focusMediaPos.m > 0
              ? `${String(focusMediaPos.n)} / ${String(focusMediaPos.m)}`
              : `${String(activeFocus + 1)} / ${String(total)}`
          }
          isVideo={focusItem?.kind === "media" && focusItem.type === "video"}
          showInfo={settings.focus_info_visible}
          showFilmstrip={settings.filmstrip_visible}
          showNeighbors={settings.focus_neighbors}
          skipFit={settings.focus_neighbor_skip_fit}
          loop={settings.video_loop}
          muted={settings.video_muted}
          onClose={closeFocus}
          onInfo={() => {
            updateSettings({ focus_info_visible: !settings.focus_info_visible });
          }}
          onFilmstrip={() => {
            updateSettings({ filmstrip_visible: !settings.filmstrip_visible });
          }}
          onNeighbors={() => {
            updateSettings({ focus_neighbors: !settings.focus_neighbors });
          }}
          onSkipFit={() => {
            updateSettings({ focus_neighbor_skip_fit: !settings.focus_neighbor_skip_fit });
          }}
          onLoop={() => {
            updateSettings({ video_loop: !settings.video_loop });
          }}
          onMute={() => {
            updateSettings({ video_muted: !settings.video_muted });
          }}
        />
        <FocusView
          list={list}
          index={activeFocus}
          mediaIndices={focusMediaIdxs}
          showInfo={settings.focus_info_visible}
          loop={settings.video_loop}
          muted={settings.video_muted}
          neighbors={settings.focus_neighbors}
          skipFit={settings.focus_neighbor_skip_fit}
          version={version}
          tags={tags}
          onSelect={focusAt}
          onToggleTag={(mediaId, tagId) => toggleTag(tagId, mediaId)}
          onToggleImportant={(mediaId, important) => toggleImportant({ media_ids: [mediaId], folder_ids: [] }, important)}
          onTagCreated={loadTagsAndViews}
          onOpenZip={(zipId) => {
            navigate({ view: "zip", folderId: nav.folderId, flat: false, zipMediaId: zipId, zipSubpath: "" });
          }}
          onVideo={onVideo}
        />
      </div>
    );
  } else if (settings.view_mode === "list") {
    main = (
      <ListView
        list={list}
        version={version}
        selection={activeSelection}
        focusIndex={activeFocus}
        columns={settings.list_columns}
        onColumns={(columns) => {
          updateSettings({ list_columns: columns });
        }}
        onItemClick={onItemClick}
        onItemMenu={onItemMenu}
        onOpen={openIndex}
        onBackground={() => {
          advanceTo(null);
          setMenu(null);
        }}
        onBackgroundMenu={onBackgroundMenu}
        {...dropProps}
      />
    );
  } else {
    main = (
      <Grid
        list={list}
        version={version}
        tileSize={settings.thumb_size}
        selection={activeSelection}
        focusIndex={activeFocus}
        hoverPreviews={settings.hover_previews}
        onLayout={onLayout}
        onItemClick={onItemClick}
        onItemMenu={onItemMenu}
        onOpen={openIndex}
        onBackground={() => {
          advanceTo(null);
          setMenu(null);
        }}
        onBackgroundMenu={onBackgroundMenu}
        onRubberBand={onRubberBand}
        {...dropProps}
      />
    );
  }

  const menuAction = (label: string, action: () => void, disabled = false) => (
    <button
      key={label}
      role="menuitem"
      disabled={disabled}
      onClick={() => {
        setMenu(null);
        action();
      }}
    >
      {label}
    </button>
  );

  return (
    <div className={appClass}>
      <TopBar
        nav={nav}
        crumbs={list.breadcrumb}
        viewMode={settings.view_mode}
        sortField={settings.sort_field}
        sortDesc={settings.sort_desc}
        sidebarVisible={settings.sidebar_visible}
        search={search}
        searchRef={searchInput}
        tags={tags}
        dragType={DRAG_TYPE}
        onDropOnFolder={onDropOnFolder}
        onDropFiles={onDropFiles}
        onUpload={
          uploadFolderId === null
            ? null
            : (files) => {
                void uploadInto(uploadFolderId, files);
              }
        }
        onImportLinks={
          importEnabled && drive?.connected
            ? () => {
                setImportOpen(true);
              }
            : null
        }
        onNavigate={(next) => {
          navigate(next);
        }}
        onViewMode={(mode) => {
          updateSettings({ view_mode: mode });
        }}
        onSort={(field, desc) => {
          updateSettings({ sort_field: field, sort_desc: desc });
          setSelection(EMPTY);
        }}
        onReshuffle={() => {
          setSeed((s) => s + 1);
        }}
        onToggleSidebar={() => {
          updateSettings({ sidebar_visible: !settings.sidebar_visible });
        }}
        onFlat={(flat) => {
          navigate({ ...nav, flat });
        }}
        canUndo={canUndo}
        canRedo={canRedo}
        onUndo={() => void handleUndo()}
        onRedo={() => void handleRedo()}
        onSearch={setSearch}
        onSavedViewCreated={loadTagsAndViews}
      />

      {settings.sidebar_visible && (
        <Sidebar
          nav={nav}
          drive={drive}
          rootFolderId={rootFolderId}
          inArchive={inArchive}
          savedViews={savedViews}
          tags={tags}
          dragType={DRAG_TYPE}
          onDropOnFolder={onDropOnFolder}
          onDropFiles={onDropFiles}
          onNavigate={(next) => {
            setSearch("");
            navigate(next);
          }}
          onSelectSavedView={(view) => {
            setSearch(view.query);
            navigate({ view: "all", folderId: null, flat: true });
          }}
          onToggleSavedViewImportant={(view) => {
            void send("PUT", `/api/saved-views/${String(view.id)}`, { important: !view.important }).then(() => {
              loadTagsAndViews();
              list.refresh();
            });
          }}
          onDeleteSavedView={(view) => {
            setConfirm({
              title: "Delete saved view?",
              message: `"${view.name}" will be removed. Files are not changed.`,
              confirmLabel: "Delete",
              danger: true,
              onConfirm: () => {
                void send("DELETE", `/api/saved-views/${String(view.id)}`).then(loadTagsAndViews);
              },
            });
          }}
          onOpenTags={() => {
            setTagBrowserOpen(true);
          }}
          onOpenHistory={() => {
            setHistoryOpen(true);
          }}
          onLock={lock}
          onQuit={onQuit ? quit : null}
        />
      )}

      <main
        className={dropping ? "main drop-files" : "main"}
        onDragOver={(e) => {
          if (!inLibrary || !hasFiles(e.dataTransfer)) return;
          if (e.defaultPrevented) {
            setDropping(false);
            return;
          }
          e.preventDefault();
          e.dataTransfer.dropEffect = "copy";
          setDropping(uploadFolderId !== null);
        }}
        onDragLeave={(e) => {
          if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) setDropping(false);
        }}
        onDrop={(e) => {
          if (!inLibrary || !hasFiles(e.dataTransfer) || e.defaultPrevented) return;
          e.preventDefault();
          setDropping(false);
          if (uploadFolderId === null) addToast("Open a folder to upload files into it");
          else void uploadInto(uploadFolderId, [...e.dataTransfer.files]);
        }}
      >
        {main}
        {inLibrary && !showFocus && !list.loaded && !list.failed && <Loading label="Loading files…" />}
        {empty && !showFocus && inLibrary && (
          <EmptyState view={nav.view} />
        )}
      </main>

      {inLibrary && menu?.kind === "background" && (
        <FloatingMenu x={menu.x} y={menu.y}>
          {canNewFolder &&
            menuAction("New folder", () => {
              setNewFolderOpen(true);
            })}
          {menuAction("Paste", () => void paste(), !canPaste)}
          {menuAction("Select all", () => {
            setSelection((sel) => selectAll(sel));
          })}
        </FloatingMenu>
      )}

      {inLibrary && menu?.kind === "item" && (
        <FloatingMenu x={menu.x} y={menu.y}>
          {menuAction("Open", () => {
            if (activeFocus !== null) openIndex(activeFocus);
          })}
          {menuAction("Select all", () => {
            setSelection((sel) => selectAll(sel));
          })}
          {canNewFolder &&
            menuAction("New folder", () => {
              setNewFolderOpen(true);
            })}
          <hr />
          {menuAction("Tags…", () => {
            setTagPickerOpen(true);
          })}
          {menuAction(focusItem?.important ? "Remove Favorite" : "Mark Favorite", () => void toggleImportant())}
          {menuAction("Rename…", () => void onRename())}
          {menuAction("Move to…", () => void onMove())}
          {menuAction("Download", () => void downloadSelected())}
          {canArchive && menuAction("Archive", () => void archiveSelected())}
          {canExtract && menuAction("Extract", () => void onExtract(false))}
          {canExtract && canArchive && menuAction("Extract and archive", () => void onExtract(true))}
          {canSplitPdfs && menuAction("Pages to images", () => void onSplitPdfs(false))}
          {canSplitPdfs && canArchive && menuAction("Pages to images and archive", () => void onSplitPdfs(true))}
          <hr />
          {menuAction("Cut", () => void toClipboard("cut"))}
          {menuAction("Copy", () => void toClipboard("copy"))}
          {menuAction("Paste", () => void paste(), !canPaste)}
          <hr />
          {menuAction("Move to trash", () => void trashSelected())}
        </FloatingMenu>
      )}

      {inLibrary && (
        <div className="hotbar-dock">
          {showFocus && settings.filmstrip_visible && (
            <Filmstrip
              list={list}
              index={activeFocus}
              mediaIndices={focusMediaIdxs}
              collapsed={settings.filmstrip_collapsed}
              onSelect={focusAt}
              onCollapse={(collapsed) => {
                updateSettings({ filmstrip_collapsed: collapsed });
              }}
            />
          )}
          {settings.hotbar_visible && tagPickerOpen && (
            <TagPicker
              tags={tags}
              activeTagIds={activeTagIds}
              someTagIds={someTagIds}
              onToggleTag={(tagId) => void toggleTag(tagId)}
              onTagCreated={loadTagsAndViews}
              onClose={() => {
                setTagPickerOpen(false);
              }}
            />
          )}

          {settings.hotbar_visible && (
            <Hotbar
              hasSelection={hasSelection}
              pinnedTags={pinnedTags}
              activeTagIds={activeTagIds}
              someTagIds={someTagIds}
              isImportant={focusItem?.important ?? false}
              onTogglePinnedTag={(slot) => {
                perform(`tag${String(slot)}` as ActionId);
              }}
              onUnpin={unpin}
              onReorderPinned={reorderPinned}
              onToggleTagsPicker={() => {
                setTagPickerOpen((o) => !o);
              }}
              onToggleImportant={() => void toggleImportant()}
              onRename={() => void onRename()}
              onMove={() => void onMove()}
              canExtract={canExtract}
              onExtract={() => void onExtract(false)}
              onExtractArchive={() => void onExtract(true)}
              canSplitPdfs={canSplitPdfs}
              onSplitPdfs={() => void onSplitPdfs(false)}
              onSplitPdfsArchive={() => void onSplitPdfs(true)}
              onTrash={() => void trashSelected()}
              canArchive={canArchive}
              onArchive={() => void archiveSelected()}
              onDownload={() => void downloadSelected()}
              openProjectName={openProject?.name}
              onProject={() => void onProject()}
              onHide={() => {
                updateSettings({ hotbar_visible: false });
              }}
            />
          )}
          {!settings.hotbar_visible && (
            <HotbarTab
              onShow={() => {
                updateSettings({ hotbar_visible: true });
              }}
            />
          )}
        </div>
      )}

      <StatusBar
        uploads={uploads}
        total={total}
        selected={selectedCount}
        selectedBytes={selectedCount > 0 ? summary.bytes : 0}
        status={status}
        drive={drive}
        autoAdvance={inLibrary ? settings.auto_advance : undefined}
        onToggleAutoAdvance={() => {
          perform("autoAdvance");
        }}
        onCancelJob={onCancelJob}
        onToggleLocalSync={(paused) => {
          void send("POST", "/api/drive/local-sync/pause", { paused }).catch(() => undefined);
        }}
        onShowErrors={() => {
          navigate({ view: "settings", folderId: null, flat: false });
          setSettingsAnchor("errors");
        }}
      />

      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      {singleRename && (
        <SingleRenameModal
          name={singleRename.name}
          onClose={() => {
            setSingleRename(null);
          }}
          onRename={async (newName) => {
            const body =
              singleRename.kind === "media"
                ? { media_id: singleRename.id, new_name: newName }
                : { folder_id: singleRename.id, new_name: newName };
            const res = await send<{ batch_id: string; name: string }>("POST", "/api/actions/rename", body);
            addToast(`Renamed to "${res.name}"`, res.batch_id);
            refreshAfterAction();
          }}
        />
      )}

      {batchRename && (
        <BatchRenameModal
          mediaIds={batchRename}
          onClose={() => {
            setBatchRename(null);
          }}
          onApplied={(desc, batchId, queuedJobId) => {
            if (queuedJobId) trackJob(queuedJobId);
            addToast(desc, batchId);
            refreshAfterAction();
          }}
        />
      )}

      {moveTargets && (
        <MoveModal
          targets={moveTargets}
          recent={settings.recent_move_targets}
          onClose={() => {
            setMoveTargets(null);
          }}
          onDone={(desc, batchId, folderId, copied) => {
            addToast(desc, batchId);
            rememberTarget(folderId);
            if (!copied && advances("move")) advanceTo(survivorAfterRemoval());
            refreshAfterAction();
          }}
          onNewFolder={() => {
            setNewFolderOpen(true);
          }}
        />
      )}

      {newFolderOpen && (
        <NewFolderModal
          currentFolderId={newFolderParentId}
          onClose={() => {
            setNewFolderOpen(false);
          }}
          onCreated={(desc, batchId) => {
            addToast(desc, batchId);
            refreshAfterAction();
          }}
        />
      )}

      {importOpen && (
        <ImportLinksModal
          folder={settings.import_folder}
          onClose={() => {
            setImportOpen(false);
          }}
          onStarted={onImportStarted}
        />
      )}

      {tagBrowserOpen && (
        <TagBrowser
          tags={tags}
          activeTagName={tags.find((t) => tagClause(t.name) === search.trim())?.name ?? null}
          onSelect={(tag) => {
            setSearch(tagClause(tag.name));
            navigate({ view: "all", folderId: null, flat: true });
          }}
          onMoveTag={async (tagId, parentId) => {
            try {
              await send("PATCH", `/api/tags/${String(tagId)}`, { parent_id: parentId ?? 0 });
              loadTagsAndViews();
            } catch (err: unknown) {
              addToast(err instanceof Error ? err.message : "Couldn't move tag");
            }
          }}
          onClose={() => {
            setTagBrowserOpen(false);
          }}
        />
      )}
      {historyOpen && (
        <HistoryModal
          onClose={() => {
            setHistoryOpen(false);
          }}
          onUndoTo={handleUndoTo}
        />
      )}

      {inLibrary && cheatOpen && (
        <CheatSheetModal
          overrides={settings.hotkeys}
          onClose={() => {
            setCheatOpen(false);
          }}
        />
      )}

      {confirm && (
        <ConfirmModal
          {...confirm}
          onClose={() => {
            setConfirm(null);
          }}
        />
      )}

      {duplicateUploads && (
        <DuplicateUploadModal
          duplicates={duplicateUploads.duplicates}
          onUploadAnyway={() => {
            const { folderId, batchId, duplicates } = duplicateUploads;
            void uploadInto(
              folderId,
              duplicates.map((d) => d.file),
              true,
              batchId,
            );
          }}
          onClose={() => {
            setDuplicateUploads(null);
          }}
        />
      )}
    </div>
  );
}

function FloatingMenu({ x, y, children }: { x: number; y: number; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: x, top: y });
  useLayoutEffect(() => {
    const box = ref.current?.getBoundingClientRect();
    if (!box) return;
    setPos({
      left: Math.max(4, Math.min(x, window.innerWidth - box.width - 4)),
      top: Math.max(4, Math.min(y, window.innerHeight - box.height - 4)),
    });
  }, [x, y]);
  return (
    <div ref={ref} className="menu-panel context-menu" role="menu" style={{ position: "fixed", right: "auto", ...pos }}>
      {children}
    </div>
  );
}

function EmptyState({ view }: { view: Nav["view"] }) {
  let text = "This folder is empty.";
  if (view === "recent") text = "Files you open in Triptych appear here.";
  else if (view === "all") text = "No images or videos found yet. Connect Google Drive in Settings.";
  else if (view === "important") text = "No favorites yet.";
  else if (view === "archive") {
    text =
      "Nothing archived yet. Select files or folders and press Shift+A, or choose Archive from the right-click menu, to move them to the Archive folder in Google Drive.";
  }
  return <div className="empty">{text}</div>;
}
