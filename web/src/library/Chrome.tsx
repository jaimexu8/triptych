import { type RefObject, useState } from "react";
import { formatBytes, formatCount } from "./format";
import { FilterPanel } from "./FilterPanel";
import {
  SORT_LABELS,
  type Crumb,
  type DriveStatus,
  type PinnedTag,
  type SavedView,
  type SortField,
  type Source,
  type Status,
  type Tag,
  type TagGroup,
} from "./types";

export type Place =
  | "sources"
  | "folder"
  | "zip"
  | "all"
  | "recent"
  | "important"
  | "settings"
  | "duplicates"
  | "projects"
  | "project_editor";

export function isLibraryView(view: Place): view is "sources" | "folder" | "all" | "recent" | "important" {
  return view === "sources" || view === "folder" || view === "all" || view === "recent" || view === "important";
}

export interface Nav {
  view: Place;
  folderId: number | null;
  flat: boolean;
  projectId?: number | null;
  zipMediaId?: number | null;
  zipSubpath?: string;
  zipEntryPath?: string | null;
}

interface DropTarget {
  dragType: string;
  onDropOnFolder: (folderId: number, copy: boolean) => void;
}

function useDrop(folderId: number | null, target: DropTarget) {
  const [over, setOver] = useState(false);
  if (folderId === null) return { over: false, handlers: {} };
  return {
    over,
    handlers: {
      onDragOver: (e: React.DragEvent) => {
        if (!e.dataTransfer.types.includes(target.dragType)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = e.altKey ? "copy" : "move";
        setOver(true);
      },
      onDragLeave: () => {
        setOver(false);
      },
      onDrop: (e: React.DragEvent) => {
        e.preventDefault();
        setOver(false);
        target.onDropOnFolder(folderId, e.altKey);
      },
    },
  };
}

function FolderButton({
  folderId,
  target,
  className,
  children,
  ...rest
}: {
  folderId: number | null;
  target: DropTarget;
  className?: string;
  children: React.ReactNode;
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const drop = useDrop(folderId, target);
  return (
    <button className={[className, drop.over ? "drop-over" : ""].filter(Boolean).join(" ")} {...rest} {...drop.handlers}>
      {children}
    </button>
  );
}

interface SidebarProps extends DropTarget {
  nav: Nav;
  sources: Source[];
  drive: DriveStatus | null;
  rootFolderId: number | null;
  inArchive: boolean;
  savedViews: SavedView[];
  tags: Tag[];
  onNavigate: (nav: Nav) => void;
  onSelectSavedView: (view: SavedView) => void;
  onToggleSavedViewImportant: (view: SavedView) => void;
  onDeleteSavedView: (view: SavedView) => void;
  onSelectTag: (tag: Tag) => void;
  onOpenHistory: () => void;
  onLock: () => void;
  onQuit: () => void;
}

export function Sidebar({
  nav,
  sources,
  drive,
  rootFolderId,
  inArchive,
  savedViews,
  tags,
  dragType,
  onDropOnFolder,
  onNavigate,
  onSelectSavedView,
  onToggleSavedViewImportant,
  onDeleteSavedView,
  onSelectTag,
  onOpenHistory,
  onLock,
  onQuit,
}: SidebarProps) {
  const target = { dragType, onDropOnFolder };
  const current = (view: Place, folderId: number | null = null) =>
    nav.view === view && !inArchive && (folderId === null || rootFolderId === folderId) ? "page" : undefined;
  const archiveFolderId = drive?.archive_folder_id ?? null;

  return (
    <nav className="sidebar" aria-label="Library">
      {drive?.connected &&
        (drive.root_folder_id === null ? (
          <span className="muted" title={drive.last_error ?? undefined}>
            {drive.last_error ? "Can't reach Google Drive" : "Reading Google Drive…"}
          </span>
        ) : (
          <FolderButton
            folderId={drive.root_folder_id}
            target={target}
            title={drive.account ?? undefined}
            aria-current={current("folder", drive.root_folder_id)}
            onClick={() => {
              onNavigate({ view: "folder", folderId: drive.root_folder_id, flat: false });
            }}
          >
            Google Drive
          </FolderButton>
        ))}
      <button
        aria-current={current("all")}
        onClick={() => {
          onNavigate({ view: "all", folderId: null, flat: true });
        }}
      >
        All files
      </button>
      <div className="group" />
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
          <FolderButton
            key={s.id}
            folderId={s.root_folder_id}
            target={target}
            className="indent"
            title={s.path}
            aria-current={current("folder", s.root_folder_id)}
            onClick={() => {
              onNavigate({ view: "folder", folderId: s.root_folder_id, flat: false });
            }}
          >
            {s.path.split("/").filter(Boolean).pop() ?? s.path}
          </FolderButton>
        ),
      )}
      <div className="group" />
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
        ★ Favorites
      </button>
      <button
        aria-current={current("projects") ?? current("project_editor")}
        onClick={() => {
          onNavigate({ view: "projects", folderId: null, flat: false });
        }}
      >
        Projects
      </button>
      {drive?.connected && (
        <button
          aria-current={inArchive ? "page" : undefined}
          disabled={archiveFolderId === null}
          title={archiveFolderId === null ? "Nothing archived yet" : "Archive folder in Google Drive"}
          onClick={() => {
            if (archiveFolderId !== null) onNavigate({ view: "folder", folderId: archiveFolderId, flat: false });
          }}
        >
          Archive
        </button>
      )}
      <button
        aria-current={current("duplicates")}
        onClick={() => {
          onNavigate({ view: "duplicates", folderId: null, flat: true });
        }}
      >
        Duplicates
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
                aria-pressed={v.important}
                style={{ padding: "0 4px", fontSize: 11, color: v.important ? "var(--hl)" : "var(--muted)" }}
                title={v.important ? "Files in this view are Favorites. Click to stop." : "Make files in this view Favorites"}
                onClick={() => {
                  onToggleSavedViewImportant(v);
                }}
              >
                {v.important ? "★" : "☆"}
              </button>
              <button
                type="button"
                className="ghost"
                style={{ padding: "0 4px", fontSize: 11, color: "var(--muted)" }}
                title="Delete saved view"
                onClick={() => {
                  onDeleteSavedView(v);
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
              title={t.path}
              onClick={() => { onSelectTag(t); }}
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

interface TopBarProps extends DropTarget {
  nav: Nav;
  crumbs: Crumb[];
  viewMode: "grid" | "list";
  sortField: SortField;
  sortDesc: boolean;
  sidebarVisible: boolean;
  search: string;
  searchRef: RefObject<HTMLInputElement | null>;
  tags: Tag[];
  tagGroups: TagGroup[];
  onNavigate: (nav: Nav) => void;
  onViewMode: (mode: "grid" | "list") => void;
  onSort: (field: SortField, desc: boolean) => void;
  onReshuffle: () => void;
  onToggleSidebar: () => void;
  onFlat: (flat: boolean) => void;
  onSearch: (query: string) => void;
  onSavedViewCreated: () => void;
}

const TITLES: Record<Place, string> = {
  sources: "Local folders",
  folder: "Local folders",
  all: "All files",
  recent: "Recent",
  important: "Favorites",
  settings: "Settings",
  duplicates: "Duplicates",
  projects: "Projects",
  project_editor: "Project Editor",
  zip: "Zip archive",
};

export function TopBar(props: TopBarProps) {
  const { nav, crumbs, viewMode, sortField, sortDesc } = props;
  const [sortOpen, setSortOpen] = useState(false);
  const browsing = isLibraryView(nav.view);
  const target = { dragType: props.dragType, onDropOnFolder: props.onDropOnFolder };
  const onDrive = nav.view === "folder" && crumbs[0]?.source === "drive";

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
            if (onDrive && crumbs[0]) props.onNavigate({ view: "folder", folderId: crumbs[0].id, flat: false });
            else props.onNavigate({ view: nav.view === "folder" ? "sources" : nav.view, folderId: null, flat: nav.flat });
          }}
        >
          {onDrive ? "Google Drive" : TITLES[nav.view]}
        </button>
        {nav.view === "folder" &&
          (onDrive ? crumbs.slice(1) : crumbs).map((c) => (
            <span key={c.id} style={{ display: "contents" }}>
              <span className="sep">›</span>
              <FolderButton
                folderId={c.id}
                target={target}
                onClick={() => {
                  props.onNavigate({ view: "folder", folderId: c.id, flat: false });
                }}
              >
                {c.name}
              </FolderButton>
            </span>
          ))}
      </div>

      {browsing && (
        <FilterPanel
          inputRef={props.searchRef}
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
    </header>
  );
}

interface StatusBarProps {
  total: number;
  selected: number;
  selectedBytes: number;
  status: Status | null;
  drive: DriveStatus | null;
  onShowErrors: () => void;
  onCancelJob?: (jobId: string) => void;
}

export function StatusBar({ total, selected, selectedBytes, status, drive, onShowErrors, onCancelJob }: StatusBarProps) {
  let work = "";
  const activeJobs = status?.active_jobs ?? [];
  if (status && activeJobs.length === 0) {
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
      {activeJobs.map((job) => (
        <span key={job.id} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span>
            {job.label}: {formatCount(job.done)} / {formatCount(job.total)}
          </span>
          <progress value={job.done} max={Math.max(1, job.total)} style={{ width: 72, height: 8 }} />
          {onCancelJob && (
            <button
              type="button"
              onClick={() => {
                onCancelJob(job.id);
              }}
            >
              Cancel
            </button>
          )}
        </span>
      ))}
      {status && status.errors > 0 && (
        <button onClick={onShowErrors}>
          {formatCount(status.errors)} file{status.errors === 1 ? "" : "s"} couldn't be read
        </button>
      )}
      {work && <span>{work}</span>}
      {drive?.connected && drive.last_error && (
        <span className="warning">
          Google Drive offline{drive.waiting > 0 ? `, ${formatCount(drive.waiting)} waiting` : ""}
        </span>
      )}
      {drive?.connected && !drive.last_error && drive.waiting > 0 && (
        <span>Syncing, {formatCount(drive.waiting)} waiting</span>
      )}
      {drive?.connected && drive.failed > 0 && (
        <span className="warning" title="Drive's version was kept">
          {formatCount(drive.failed)} change{drive.failed === 1 ? "" : "s"} not applied on Drive
        </span>
      )}
      {drive?.connected && !drive.indexed && !drive.last_error && <span>Reading Google Drive…</span>}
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
  autoAdvance: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onOpen: () => void;
  onClose: () => void;
  onSelectAll: () => void;
  onInfo: () => void;
  onLoop: () => void;
  onMute: () => void;
  onTogglePinnedTag: (slot: number) => void;
  onUnpin: (tagId: number) => void;
  onReorderPinned: (tagId: number, slot: number) => void;
  onToggleTagsPicker: () => void;
  onToggleImportant: () => void;
  onToggleAutoAdvance: () => void;
  onRename: () => void;
  onMove: () => void;
  onExtract?: () => void;
  onExtractArchive?: () => void;
  canExtract?: boolean;
  onTrash: () => void;
  onArchive?: () => void;
  canArchive?: boolean;
  onProject: () => void;
  openProjectName?: string | null | undefined;
  onUndo: () => void;
  onRedo: () => void;
  onHide: () => void;
  showFilmstrip: boolean;
  showNeighbors: boolean;
  onFilmstrip: () => void;
  onNeighbors: () => void;
}

const PIN_TYPE = "application/x-triptych-pin";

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
          <button aria-pressed={props.showFilmstrip} onClick={props.onFilmstrip} title="Show thumbnails of the other files (S)">
            Thumbnails<kbd>S</kbd>
          </button>
          <button
            aria-pressed={props.showNeighbors}
            onClick={props.onNeighbors}
            title="Show the previous and next files beside this one when they fit (N)"
          >
            Prev / Next<kbd>N</kbd>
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
            onContextMenu={(e) => {
              e.preventDefault();
              props.onUnpin(p.tag.id);
            }}
            draggable
            onDragStart={(e) => {
              e.dataTransfer.setData(PIN_TYPE, String(p.tag.id));
              e.dataTransfer.effectAllowed = "move";
            }}
            onDragOver={(e) => {
              if (e.dataTransfer.types.includes(PIN_TYPE)) e.preventDefault();
            }}
            onDrop={(e) => {
              const tagId = Number(e.dataTransfer.getData(PIN_TYPE));
              if (tagId) props.onReorderPinned(tagId, p.slot);
            }}
            disabled={!props.hasSelection}
            aria-pressed={all ? true : some ? "mixed" : false}
            title={`Toggle tag "${p.tag.name}" (${String(p.slot)}). Drag to reorder, right-click to unpin.`}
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
        title="Toggle Favorite (F)"
      >
        ★<kbd>F</kbd>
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

      {props.canExtract && props.onExtract && (
        <button
          onClick={props.onExtract}
          disabled={!props.hasSelection}
          title="Extract selected zip archives (E)"
        >
          Extract<kbd>E</kbd>
        </button>
      )}

      {props.canExtract && props.canArchive && props.onExtractArchive && (
        <button
          onClick={props.onExtractArchive}
          disabled={!props.hasSelection}
          title="Extract selected zip archives, then move the zips to the Archive folder (Shift+E)"
        >
          Extract + archive<kbd>⇧E</kbd>
        </button>
      )}

      {props.canArchive && props.onArchive && (
        <button
          onClick={props.onArchive}
          disabled={!props.hasSelection}
          title="Move to the Archive folder in Google Drive (Shift+A)"
        >
          Archive<kbd>⇧A</kbd>
        </button>
      )}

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
        disabled={!props.hasSelection}
        title={props.openProjectName ? `Add to ${props.openProjectName} (P)` : "Add to open project (P)"}
      >
        {props.openProjectName ? `+ ${props.openProjectName}` : "Project"}<kbd>P</kbd>
      </button>

      <span className="spacer" />

      <button aria-pressed={props.autoAdvance} onClick={props.onToggleAutoAdvance} title="Toggle auto-advance (A)">
        Auto-advance<kbd>A</kbd>
      </button>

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

      <button className="ghost" aria-label="Hide hotbar" title="Hide hotbar (H)" onClick={props.onHide}>
        ▾
      </button>
    </div>
  );
}

export function HotbarTab({ onShow }: { onShow: () => void }) {
  return (
    <div className="hotbar-tab">
      <button className="ghost" aria-label="Show hotbar" title="Show hotbar (H)" onClick={onShow}>
        ▴ Hotbar<kbd>H</kbd>
      </button>
    </div>
  );
}
