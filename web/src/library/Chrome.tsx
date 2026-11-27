import { useState } from "react";
import { formatBytes, formatCount } from "./format";
import { FilterPanel } from "./FilterPanel";
import {
  SORT_LABELS,
  type Crumb,
  type PinnedTag,
  type SavedView,
  type SortField,
  type Source,
  type Status,
  type Tag,
  type TagGroup,
} from "./types";

export type Place = "sources" | "folder" | "all" | "recent" | "important" | "settings";

export interface Nav {
  view: Place;
  folderId: number | null;
  flat: boolean;
}

interface SidebarProps {
  nav: Nav;
  sources: Source[];
  rootFolderId: number | null;
  savedViews: SavedView[];
  tags: Tag[];
  onNavigate: (nav: Nav) => void;
  onSelectSavedView: (view: SavedView) => void;
  onDeleteSavedView: (id: number) => void;
  onSelectTag: (tagName: string) => void;
  onOpenHistory: () => void;
  onLock: () => void;
  onQuit: () => void;
}

export function Sidebar({
  nav,
  sources,
  rootFolderId,
  savedViews,
  tags,
  onNavigate,
  onSelectSavedView,
  onDeleteSavedView,
  onSelectTag,
  onOpenHistory,
  onLock,
  onQuit,
}: SidebarProps) {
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
      <button
        aria-current={current("important")}
        onClick={() => {
          onNavigate({ view: "important", folderId: null, flat: true });
        }}
      >
        ★ Important
      </button>

      {savedViews.length > 0 && (
        <>
          <div className="group">Saved views</div>
          {savedViews.map((v) => (
            <div
              key={v.id}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                paddingRight: 4,
              }}
            >
              <button
                style={{ flex: 1, textAlign: "left" }}
                title={v.query}
                onClick={() => { onSelectSavedView(v); }}
              >
                {v.name}
              </button>
              <button
                type="button"
                className="ghost"
                style={{ padding: "0 4px", fontSize: 11, color: "var(--muted)" }}
                title="Delete saved view"
                onClick={(e) => {
                  e.stopPropagation();
                  onDeleteSavedView(v.id);
                }}
              >
                ✕
              </button>
            </div>
          ))}
        </>
      )}

      {tags.length > 0 && (
        <>
          <div className="group">Tags</div>
          {tags.slice(0, 15).map((t) => (
            <button
              key={t.id}
              className="indent"
              onClick={() => { onSelectTag(t.name); }}
              style={{ display: "flex", alignItems: "center", gap: 6 }}
            >
              {t.color && <span className="dot" style={{ background: t.color, width: 6, height: 6, borderRadius: "50%" }} />}
              <span>{t.name}</span>
            </button>
          ))}
        </>
      )}

      <div className="spacer" />
      <button onClick={onOpenHistory}>History</button>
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
  search: string;
  tags: Tag[];
  tagGroups: TagGroup[];
  onNavigate: (nav: Nav) => void;
  onViewMode: (mode: "grid" | "list") => void;
  onThumbSize: (size: number) => void;
  onSort: (field: SortField, desc: boolean) => void;
  onReshuffle: () => void;
  onToggleSidebar: () => void;
  onToggleHotbar: () => void;
  onFlat: (flat: boolean) => void;
  onSearch: (query: string) => void;
  onSavedViewCreated: () => void;
}

const TITLES: Record<Place, string> = {
  sources: "Local folders",
  folder: "Local folders",
  all: "All files",
  recent: "Recent",
  important: "Important",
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
        <FilterPanel
          search={props.search}
          onSearch={props.onSearch}
          tags={props.tags}
          tagGroups={props.tagGroups}
          onSavedViewCreated={props.onSavedViewCreated}
        />
      )}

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
  hasSelection: boolean;
  pinnedTags: PinnedTag[];
  activeTagIds: Set<number>;
  someTagIds: Set<number>;
  isImportant: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onOpen: () => void;
  onClose: () => void;
  onSelectAll: () => void;
  onInfo: () => void;
  onLoop: () => void;
  onMute: () => void;
  onTogglePinnedTag: (slot: number) => void;
  onToggleTagsPicker: () => void;
  onToggleImportant: () => void;
  onRename: () => void;
  onMove: () => void;
  onTrash: () => void;
  onProject: () => void;
  onUndo: () => void;
  onRedo: () => void;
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

      {/* Pinned tags 1-9 */}
      {props.pinnedTags.map((p) => {
        const all = props.activeTagIds.has(p.tag.id);
        const some = !all && props.someTagIds.has(p.tag.id);
        const className = all ? "active" : some ? "tri-some" : "";
        return (
          <button
            key={p.slot}
            className={`tag-badge ${className}`}
            onClick={() => { props.onTogglePinnedTag(p.slot); }}
            disabled={!props.hasSelection}
            title={`Toggle tag "${p.tag.name}" (${String(p.slot)})`}
          >
            {p.tag.color && <span className="dot" style={{ background: p.tag.color }} />}
            <span>{p.tag.name}</span>
            <kbd>{p.slot}</kbd>
          </button>
        );
      })}

      <button
        onClick={props.onToggleTagsPicker}
        disabled={!props.hasSelection}
        title="Tags (T)"
      >
        Tags<kbd>T</kbd>
      </button>

      <button
        aria-pressed={props.isImportant}
        onClick={props.onToggleImportant}
        disabled={!props.hasSelection}
        title="Toggle Important (I)"
      >
        ★<kbd>I</kbd>
      </button>

      <button
        onClick={props.onRename}
        disabled={!props.hasSelection}
        title="Rename (F2 / R)"
      >
        Rename<kbd>F2</kbd>
      </button>

      <button
        onClick={props.onMove}
        disabled={!props.hasSelection}
        title="Move to folder (M)"
      >
        Move<kbd>M</kbd>
      </button>

      <button
        className="danger"
        onClick={props.onTrash}
        disabled={!props.hasSelection}
        title="Move to trash (Del)"
      >
        Trash<kbd>Del</kbd>
      </button>

      <button
        onClick={props.onProject}
        title="Add to project (P)"
      >
        Project<kbd>P</kbd>
      </button>

      <span className="spacer" />

      <button
        onClick={props.onUndo}
        disabled={!props.canUndo}
        title="Undo (Ctrl+Z)"
      >
        Undo<kbd>⌘Z</kbd>
      </button>
      <button
        onClick={props.onRedo}
        disabled={!props.canRedo}
        title="Redo (Ctrl+Y)"
      >
        Redo<kbd>⌘Y</kbd>
      </button>
    </div>
  );
}
