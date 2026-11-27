import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { getJson, send } from "../api";
import { SettingsPage } from "../settings/SettingsPage";
import { Hotbar, type Nav, Sidebar, StatusBar, TopBar } from "./Chrome";
import { FocusView } from "./FocusView";
import { Grid, type GridLayout, type RubberBand } from "./Grid";
import { ListView } from "./ListView";
import { PagedList } from "./pagedList";
import {
  count,
  EMPTY,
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
import type { BrowseParams, Item, Settings, Source, Status, View } from "./types";

const STATUS_POLL_MS = 2000;
const HOME: Nav = { view: "sources", folderId: null, flat: false };

interface Remembered {
  nav: Nav;
  focusKey: string | null;
  focusOpen: boolean;
}

let remembered: Remembered | null = null;

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
}

const ARROWS: Record<string, Direction> = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };

export function Home({ onLock }: { onLock: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [nav, setNav] = useState<Nav>(remembered?.nav ?? HOME);
  const [back, setBack] = useState<Nav[]>([]);
  const [forward, setForward] = useState<Nav[]>([]);
  const [seed, setSeed] = useState(1);
  const [selection, setSelection] = useState<Selection>(EMPTY);
  const [focusIndex, setFocusIndex] = useState<number | null>(null);
  const [focusOpen, setFocusOpen] = useState(remembered?.focusOpen ?? false);
  const [pendingKey, setPendingKey] = useState<string | null>(remembered?.focusKey ?? null);
  const [status, setStatus] = useState<Status | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [summary, setSummary] = useState({ count: 0, bytes: 0 });
  const [settingsAnchor, setSettingsAnchor] = useState<string | null>(null);
  const layout = useRef<GridLayout>({ columns: 1, tileWidth: 1, rowHeight: 1 });
  const rubberBase = useRef<Selection | null>(null);
  const video = useRef<HTMLVideoElement | null>(null);
  const generation = useRef(-1);

  useEffect(() => {
    void getJson<Settings>("/api/settings").then(setSettings);
    void getJson<{ sources: Source[] }>("/api/sources").then((r) => {
      setSources(r.sources);
    });
  }, []);

  const updateSettings = useCallback((changes: Partial<Settings>) => {
    setSettings((current) => (current ? { ...current, ...changes } : current));
    void send<Settings>("PUT", "/api/settings", changes).catch(() => undefined);
  }, []);

  const browseView: View = nav.view === "settings" ? "sources" : nav.view;
  const query: BrowseParams = useMemo(
    () => ({
      view: browseView,
      folder_id: nav.folderId,
      flat: nav.flat,
      sort: settings?.sort_field ?? "name",
      desc: settings?.sort_desc ?? false,
      seed,
    }),
    [browseView, nav.folderId, nav.flat, settings?.sort_field, settings?.sort_desc, seed],
  );
  const list = useMemo(() => new PagedList(query), [query]);
  const version = useSyncExternalStore(list.subscribe, list.getVersion);

  useEffect(() => {
    void list.load();
    return () => {
      list.dispose();
    };
  }, [list]);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const next = await getJson<Status>("/api/status");
        if (cancelled) return;
        setStatus(next);
        if (generation.current !== -1 && next.generation !== generation.current) {
          list.refresh();
          if (next.scanning > 0 || next.pending > 0) {
            void getJson<{ sources: Source[] }>("/api/sources").then((r) => {
              if (!cancelled) setSources(r.sources);
            });
          }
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
  useEffect(() => {
    remembered = { nav, focusKey: focusItem?.key ?? null, focusOpen };
  }, [nav, focusItem, focusOpen]);

  const hasSelection = activeSelection.all || activeSelection.keys.size > 0;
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

  const navigate = useCallback(
    (next: Nav, focusKey: string | null = null, keepFocusOpen = false) => {
      setBack((b) => [...b, nav]);
      setForward([]);
      setNav(next);
      setSelection(EMPTY);
      setFocusIndex(null);
      setFocusOpen(keepFocusOpen);
      setPendingKey(focusKey);
      if (next.view !== "settings") setSettingsAnchor(null);
    },
    [nav],
  );

  const goBack = useCallback(() => {
    const previous = back[back.length - 1];
    if (!previous) return;
    setBack(back.slice(0, -1));
    setForward((f) => [nav, ...f]);
    setNav(previous);
    setSelection(EMPTY);
    setFocusIndex(null);
    setFocusOpen(false);
  }, [back, nav]);

  const goForward = useCallback(() => {
    const next = forward[0];
    if (!next) return;
    setForward(forward.slice(1));
    setBack((b) => [...b, nav]);
    setNav(next);
    setSelection(EMPTY);
    setFocusIndex(null);
    setFocusOpen(false);
  }, [forward, nav]);

  const openIndex = useCallback(
    (index: number) => {
      const item = list.item(index);
      if (!item) return;
      if (item.kind === "folder") {
        if (item.unavailable) return;
        navigate({ view: "folder", folderId: item.id, flat: false });
        return;
      }
      setFocusIndex(index);
      setSelection(selectOnly(item.key, index));
      setFocusOpen(true);
    },
    [list, navigate],
  );

  const onItemClick = useCallback(
    (index: number, item: Item, event: React.MouseEvent) => {
      const additive = event.metaKey || event.ctrlKey;
      setFocusIndex(index);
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

  const focusUpDown = useCallback(
    async (direction: "up" | "down") => {
      const flatView = nav.view === "all" || nav.view === "recent" || nav.flat;
      if (flatView) {
        await jumpFolder(direction === "down" ? 1 : -1);
        return;
      }
      if (direction === "down") {
        const item = activeFocus !== null ? list.item(activeFocus) : undefined;
        if (item?.kind === "folder" && !item.unavailable) {
          navigate({ view: "folder", folderId: item.id, flat: false }, null, true);
          setFocusIndex(0);
        }
        return;
      }
      const up = parentNav();
      if (up) navigate(up.nav, up.key, up.nav.view === "folder");
    },
    [nav, activeFocus, list, navigate, parentNav, jumpFolder],
  );

  useEffect(() => {
    if (nav.view === "settings" || !settings) return;
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target)) return;
      const mod = e.metaKey || e.ctrlKey;
      if ((e.altKey && e.key === "ArrowLeft") || (e.metaKey && e.key === "[")) {
        e.preventDefault();
        goBack();
        return;
      }
      if ((e.altKey && e.key === "ArrowRight") || (e.metaKey && e.key === "]")) {
        e.preventDefault();
        goForward();
        return;
      }
      if (e.key === "\\") {
        updateSettings({ sidebar_visible: !settings.sidebar_visible });
        return;
      }
      if ((e.key === "h" || e.key === "H") && !mod) {
        updateSettings({ hotbar_visible: !settings.hotbar_visible });
        return;
      }
      if (focusOpen) {
        if (e.key === "Escape") {
          setFocusOpen(false);
        } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          const next = step(activeFocus, e.key === "ArrowLeft" ? "left" : "right", 1, list.total);
          if (next !== null) {
            setFocusIndex(next);
            const it = list.item(next);
            if (it) setSelection(selectOnly(it.key, next));
          }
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
      } else if (mod && (e.key === "a" || e.key === "A")) {
        e.preventDefault();
        setSelection((s) => selectAll(s));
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
    nav.view,
    settings,
    focusOpen,
    activeFocus,
    list,
    activeSelection,
    goBack,
    goForward,
    updateSettings,
    openIndex,
    focusUpDown,
    parentNav,
    navigate,
  ]);

  const quit = useCallback(() => {
    void send("POST", "/api/quit").finally(onLock);
  }, [onLock]);

  const lock = useCallback(() => {
    void send("POST", "/api/lock").finally(onLock);
  }, [onLock]);

  const onVideo = useCallback((el: HTMLVideoElement | null) => {
    video.current = el;
  }, []);

  if (!settings) return <div className="blank" />;

  const rootFolderId = nav.view === "folder" ? (list.breadcrumb[0]?.id ?? null) : null;
  const total = list.total;
  const selectedCount = count(activeSelection, total);
  const showFocus = focusOpen && activeFocus !== null && nav.view !== "settings";
  const appClass = settings.sidebar_visible ? "app" : "app no-sidebar";
  const empty = list.loaded && total === 0;

  let main: React.ReactNode;
  if (nav.view === "settings") {
    main = <SettingsPage settings={settings} onChange={updateSettings} anchor={settingsAnchor} onQuit={quit} onLock={lock} />;
  } else if (showFocus) {
    main = (
      <FocusView
        list={list}
        index={activeFocus}
        showInfo={settings.focus_info_visible}
        loop={settings.video_loop}
        muted={settings.video_muted}
        onVideo={onVideo}
      />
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
        onOpen={openIndex}
        onBackground={() => {
          setSelection(EMPTY);
        }}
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
        onOpen={openIndex}
        onBackground={() => {
          setSelection(EMPTY);
        }}
        onRubberBand={onRubberBand}
      />
    );
  }

  return (
    <div className={appClass}>
      <TopBar
        nav={nav}
        crumbs={list.breadcrumb}
        viewMode={settings.view_mode}
        thumbSize={settings.thumb_size}
        sortField={settings.sort_field}
        sortDesc={settings.sort_desc}
        sidebarVisible={settings.sidebar_visible}
        hotbarVisible={settings.hotbar_visible}
        onNavigate={(next) => {
          navigate(next);
        }}
        onViewMode={(mode) => {
          updateSettings({ view_mode: mode });
        }}
        onThumbSize={(size) => {
          updateSettings({ thumb_size: size });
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
        onToggleHotbar={() => {
          updateSettings({ hotbar_visible: !settings.hotbar_visible });
        }}
        onFlat={(flat) => {
          navigate({ ...nav, flat });
        }}
      />
      {settings.sidebar_visible && (
        <Sidebar
          nav={nav}
          sources={sources}
          rootFolderId={rootFolderId}
          onNavigate={(next) => {
            navigate(next);
          }}
          onLock={lock}
          onQuit={quit}
        />
      )}
      <main className="main">
        {main}
        {empty && !showFocus && nav.view !== "settings" && <EmptyState view={nav.view} sources={sources.length} />}
      </main>
      {settings.hotbar_visible && (
        <Hotbar
          focusOpen={showFocus}
          position={activeFocus !== null ? `${String(activeFocus + 1)} / ${String(total)}` : ""}
          showInfo={settings.focus_info_visible}
          loop={settings.video_loop}
          muted={settings.video_muted}
          isVideo={focusItem?.kind === "media" && focusItem.type === "video"}
          canOpen={activeFocus !== null}
          onOpen={() => {
            if (activeFocus !== null) openIndex(activeFocus);
          }}
          onClose={() => {
            setFocusOpen(false);
          }}
          onSelectAll={() => {
            setSelection((s) => selectAll(s));
          }}
          onInfo={() => {
            updateSettings({ focus_info_visible: !settings.focus_info_visible });
          }}
          onLoop={() => {
            updateSettings({ video_loop: !settings.video_loop });
          }}
          onMute={() => {
            updateSettings({ video_muted: !settings.video_muted });
          }}
        />
      )}
      <StatusBar
        total={total}
        selected={selectedCount}
        selectedBytes={selectedCount > 0 ? summary.bytes : 0}
        status={status}
        onShowErrors={() => {
          setSettingsAnchor("errors");
          navigate({ view: "settings", folderId: null, flat: false });
          setSettingsAnchor("errors");
        }}
      />
    </div>
  );
}

function EmptyState({ view, sources }: { view: Nav["view"]; sources: number }) {
  let text = "This folder is empty.";
  if (view === "sources" && sources === 0) text = "No local folders yet. Add one in Settings › Local folders.";
  else if (view === "recent") text = "Files you open in Triptych appear here.";
  else if (view === "all") text = "No images or videos found yet.";
  return <div className="empty">{text}</div>;
}
