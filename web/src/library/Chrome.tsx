import { useState } from "react";
import { formatBytes, formatCount } from "./format";
import { SORT_LABELS, type Crumb, type SortField, type Source, type Status } from "./types";

export type Place = "sources" | "folder" | "all" | "recent" | "settings";

export interface Nav {
  view: Place;
  folderId: number | null;
  flat: boolean;
}

interface SidebarProps {
  nav: Nav;
  sources: Source[];
  rootFolderId: number | null;
  onNavigate: (nav: Nav) => void;
  onLock: () => void;
  onQuit: () => void;
}

export function Sidebar({ nav, sources, rootFolderId, onNavigate, onLock, onQuit }: SidebarProps) {
  const current = (view: Place, folderId: number | null = null) =>
    nav.view === view && (folderId === null || rootFolderId === folderId) ? "page" : undefined;
  return (
    <nav className="sidebar" aria-label="Library">
      <button
        aria-current={current("sources")}
        onClick={() => {
          onNavigate({ view: "sources", folderId: null, flat: false });
        }}
      >
        Local folders
      </button>
      {sources.map((s) =>
        s.root_folder_id === null ? null : (
          <button
            key={s.id}
            className="indent"
            title={s.path}
            aria-current={current("folder", s.root_folder_id)}
            onClick={() => {
              onNavigate({ view: "folder", folderId: s.root_folder_id, flat: false });
            }}
          >
            {s.path.split("/").filter(Boolean).pop() ?? s.path}
          </button>
        ),
      )}
      <button
        aria-current={current("all")}
        onClick={() => {
          onNavigate({ view: "all", folderId: null, flat: true });
        }}
      >
        All files
      </button>
      <button
        aria-current={current("recent")}
        onClick={() => {
          onNavigate({ view: "recent", folderId: null, flat: true });
        }}
      >
        Recent
      </button>
      <div className="spacer" />
      <button
        aria-current={current("settings")}
        onClick={() => {
          onNavigate({ view: "settings", folderId: null, flat: false });
        }}
      >
        Settings
      </button>
      <button onClick={onLock}>Lock</button>
      <button onClick={onQuit}>Quit</button>
    </nav>
  );
}

interface TopBarProps {
  nav: Nav;
  crumbs: Crumb[];
  viewMode: "grid" | "list";
  thumbSize: number;
  sortField: SortField;
  sortDesc: boolean;
  sidebarVisible: boolean;
  hotbarVisible: boolean;
  onNavigate: (nav: Nav) => void;
  onViewMode: (mode: "grid" | "list") => void;
  onThumbSize: (size: number) => void;
  onSort: (field: SortField, desc: boolean) => void;
  onReshuffle: () => void;
  onToggleSidebar: () => void;
  onToggleHotbar: () => void;
  onFlat: (flat: boolean) => void;
}

const TITLES: Record<Place, string> = {
  sources: "Local folders",
  folder: "Local folders",
  all: "All files",
  recent: "Recent",
  settings: "Settings",
};

export function TopBar(props: TopBarProps) {
  const { nav, crumbs, viewMode, thumbSize, sortField, sortDesc } = props;
  const [sortOpen, setSortOpen] = useState(false);
  const browsing = nav.view !== "settings";
  return (
    <header className="topbar">
      <button
        className="ghost"
        aria-pressed={props.sidebarVisible}
        title="Toggle sidebar (\)"
        onClick={props.onToggleSidebar}
      >
        ☰
      </button>
      <div className="crumbs" aria-label="Path">
        <button
          onClick={() => {
            props.onNavigate({ view: nav.view === "folder" ? "sources" : nav.view, folderId: null, flat: nav.flat });
          }}
        >
          {TITLES[nav.view]}
        </button>
        {nav.view === "folder" &&
          crumbs.map((c) => (
            <span key={c.id} style={{ display: "contents" }}>
              <span className="sep">›</span>
              <button
                onClick={() => {
                  props.onNavigate({ view: "folder", folderId: c.id, flat: false });
                }}
              >
                {c.name}
              </button>
            </span>
          ))}
      </div>
      {browsing && (
        <div className="toolbar">
          {nav.view === "folder" && (
            <button
              aria-pressed={nav.flat}
              title="Show everything in subfolders as one flat list"
              onClick={() => {
                props.onFlat(!nav.flat);
              }}
            >
              Flat
            </button>
          )}
          {viewMode === "grid" && (
            <input
              type="range"
              min={96}
              max={400}
              step={8}
              value={thumbSize}
              aria-label="Thumbnail size"
              onChange={(e) => {
                props.onThumbSize(Number(e.target.value));
              }}
            />
          )}
          <button
            aria-pressed={viewMode === "grid"}
            onClick={() => {
              props.onViewMode("grid");
            }}
          >
            Grid
          </button>
          <button
            aria-pressed={viewMode === "list"}
            onClick={() => {
              props.onViewMode("list");
            }}
          >
            List
          </button>
          <div className="menu">
            <button
              aria-haspopup="menu"
              aria-expanded={sortOpen}
              onClick={() => {
                setSortOpen((open) => !open);
              }}
            >
              Sort: {SORT_LABELS[sortField]} {sortDesc ? "↓" : "↑"}
            </button>
            {sortOpen && (
              <div className="menu-panel" role="menu">
                {(Object.keys(SORT_LABELS) as SortField[]).map((field) => (
                  <button
                    key={field}
                    role="menuitemradio"
                    aria-checked={field === sortField}
                    onClick={() => {
                      props.onSort(field, sortDesc);
                      setSortOpen(false);
                    }}
                  >
                    {SORT_LABELS[field]}
                  </button>
                ))}
                <hr />
                <button
                  role="menuitemradio"
                  aria-checked={!sortDesc}
                  onClick={() => {
                    props.onSort(sortField, false);
                    setSortOpen(false);
                  }}
                >
                  Ascending
                </button>
                <button
                  role="menuitemradio"
                  aria-checked={sortDesc}
                  onClick={() => {
                    props.onSort(sortField, true);
                    setSortOpen(false);
                  }}
                >
                  Descending
                </button>
                {sortField === "random" && (
                  <button
                    role="menuitem"
                    onClick={() => {
                      props.onReshuffle();
                      setSortOpen(false);
                    }}
                  >
                    Reshuffle
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}
      <button className="ghost" aria-pressed={props.hotbarVisible} title="Toggle hotbar (H)" onClick={props.onToggleHotbar}>
        ▭
      </button>
    </header>
  );
}

interface StatusBarProps {
  total: number;
  selected: number;
  selectedBytes: number;
  status: Status | null;
  onShowErrors: () => void;
}

export function StatusBar({ total, selected, selectedBytes, status, onShowErrors }: StatusBarProps) {
  let work = "";
  if (status) {
    if (status.scanning > 0) work = "Looking for files…";
    else if (status.pending > 0) work = `Indexing, ${formatCount(status.pending)} waiting`;
    else if (status.background_jobs > 0) work = `Making previews, ${formatCount(status.background_jobs)} waiting`;
  }
  return (
    <footer className="statusbar" aria-live="polite">
      <span>
        {formatCount(total)} item{total === 1 ? "" : "s"}
      </span>
      {selected > 0 && (
        <span>
          {formatCount(selected)} of {formatCount(total)} selected
          {selectedBytes > 0 ? `, ${formatBytes(selectedBytes)}` : ""}
        </span>
      )}
      <span className="spacer" />
      {status && status.errors > 0 && (
        <button onClick={onShowErrors}>
          {formatCount(status.errors)} file{status.errors === 1 ? "" : "s"} couldn't be read
        </button>
      )}
      {work && <span>{work}</span>}
    </footer>
  );
}

interface HotbarProps {
  focusOpen: boolean;
  position: string;
  showInfo: boolean;
  loop: boolean;
  muted: boolean;
  isVideo: boolean;
  canOpen: boolean;
  onOpen: () => void;
  onClose: () => void;
  onSelectAll: () => void;
  onInfo: () => void;
  onLoop: () => void;
  onMute: () => void;
}

export function Hotbar(props: HotbarProps) {
  return (
    <div className="hotbar" role="toolbar" aria-label="Actions">
      {props.focusOpen ? (
        <>
          <button onClick={props.onClose}>
            Back<kbd>Esc</kbd>
          </button>
          <button aria-pressed={props.showInfo} onClick={props.onInfo}>
            Info
          </button>
          {props.isVideo && (
            <>
              <button aria-pressed={props.loop} onClick={props.onLoop}>
                Loop
              </button>
              <button aria-pressed={props.muted} onClick={props.onMute}>
                Mute
              </button>
            </>
          )}
          <span className="muted">{props.position}</span>
        </>
      ) : (
        <>
          <button disabled={!props.canOpen} onClick={props.onOpen}>
            Open<kbd>Enter</kbd>
          </button>
          <button onClick={props.onSelectAll}>
            Select all<kbd>Ctrl A</kbd>
          </button>
        </>
      )}
      <span className="spacer" />
    </div>
  );
}
