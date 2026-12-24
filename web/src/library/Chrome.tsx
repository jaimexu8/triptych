import { type RefObject, useRef, useState } from "react";
import {
  Archive,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Bookmark,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock,
  Cloud,
  Copy,
  Files,
  History,
  LayoutGrid,
  Lock,
  PanelLeft,
  Power,
  Redo2,
  Settings,
  Star,
  Tag as TagIcon,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { formatBytes, formatCount } from "./format";
import { FilterPanel } from "./FilterPanel";
import { hasFiles, UPLOAD_ACCEPT, type UploadProgress } from "./upload";
import {
  SORT_LABELS,
  type BatchJob,
  type Crumb,
  type DriveStatus,
  type PinnedTag,
  type SavedView,
  type SortField,
  type Status,
  type Tag,
} from "./types";

export type Place =
  | "folder"
  | "zip"
  | "all"
  | "recent"
  | "important"
  | "archive"
  | "trash"
  | "settings"
  | "duplicates"
  | "projects"
  | "project_editor";

const LIBRARY_VIEWS = ["folder", "all", "recent", "important", "archive"] as const;

export function isLibraryView(view: Place): view is (typeof LIBRARY_VIEWS)[number] {
  return (LIBRARY_VIEWS as readonly Place[]).includes(view);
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
  onDropFiles: (folderId: number, files: File[]) => void;
}

function useDrop(folderId: number | null, target: DropTarget) {
  const [over, setOver] = useState(false);
  if (folderId === null) return { over: false, handlers: {} };
  return {
    over,
    handlers: {
      onDragOver: (e: React.DragEvent) => {
        const files = hasFiles(e.dataTransfer);
        if (!files && !e.dataTransfer.types.includes(target.dragType)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = files || e.altKey ? "copy" : "move";
        setOver(true);
      },
      onDragLeave: () => {
        setOver(false);
      },
      onDrop: (e: React.DragEvent) => {
        e.preventDefault();
        setOver(false);
        if (hasFiles(e.dataTransfer)) target.onDropFiles(folderId, [...e.dataTransfer.files]);
        else target.onDropOnFolder(folderId, e.altKey);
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
  drive: DriveStatus | null;
  rootFolderId: number | null;
  inArchive: boolean;
  savedViews: SavedView[];
  tags: Tag[];
  onNavigate: (nav: Nav) => void;
  onSelectSavedView: (view: SavedView) => void;
  onToggleSavedViewImportant: (view: SavedView) => void;
  onDeleteSavedView: (view: SavedView) => void;
  onOpenTags: () => void;
  onOpenHistory: () => void;
  onLock: () => void;
  onQuit: (() => void) | null;
}

export function Sidebar({
  nav,
  drive,
  rootFolderId,
  inArchive,
  savedViews,
  tags,
  dragType,
  onDropOnFolder,
  onDropFiles,
  onNavigate,
  onSelectSavedView,
  onToggleSavedViewImportant,
  onDeleteSavedView,
  onOpenTags,
  onOpenHistory,
  onLock,
  onQuit,
}: SidebarProps) {
  const target = { dragType, onDropOnFolder, onDropFiles };
  const current = (view: Place, folderId: number | null = null) =>
    nav.view === view && !inArchive && (folderId === null || rootFolderId === folderId) ? "page" : undefined;

  return (
    <nav className="sidebar" aria-label="Library">
      {drive?.connected &&
        (drive.root_folder_id === null ? (
          <span className="sidebar-status" title={drive.last_error ?? undefined}>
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
            <Cloud size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
            <span>Google Drive</span>
          </FolderButton>
        ))}
      <button
        aria-current={current("all")}
        onClick={() => {
          onNavigate({ view: "all", folderId: null, flat: true });
        }}
      >
        <Files size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>All files</span>
      </button>
      <div className="group" />
      <button
        aria-current={current("recent")}
        onClick={() => {
          onNavigate({ view: "recent", folderId: null, flat: true });
        }}
      >
        <Clock size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Recent</span>
      </button>
      <button
        aria-current={current("important")}
        onClick={() => {
          onNavigate({ view: "important", folderId: null, flat: true });
        }}
      >
        <Star size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Favorites</span>
      </button>
      <button
        aria-current={current("projects") ?? current("project_editor")}
        onClick={() => {
          onNavigate({ view: "projects", folderId: null, flat: false });
        }}
      >
        <LayoutGrid size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Projects</span>
      </button>
      {drive?.connected && (
        <button
          aria-current={inArchive || nav.view === "archive" ? "page" : undefined}
          title="Archive folder in Google Drive"
          onClick={() => {
            onNavigate({ view: "archive", folderId: null, flat: false });
          }}
        >
          <Archive size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
          <span>Archive</span>
        </button>
      )}
      {drive?.connected && (
        <button
          aria-current={current("trash")}
          title="Items in Google Drive trash"
          onClick={() => {
            onNavigate({ view: "trash", folderId: null, flat: false });
          }}
        >
          <Trash2 size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
          <span>Drive trash</span>
        </button>
      )}
      <button
        aria-current={current("duplicates")}
        onClick={() => {
          onNavigate({ view: "duplicates", folderId: null, flat: true });
        }}
      >
        <Copy size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Duplicates</span>
      </button>

      {savedViews.length > 0 && (
        <>
          <div className="group">Saved views</div>
          {savedViews.map((v) => (
            <div key={v.id} className="sidebar-saved-row">
              <button
                title={v.query}
                onClick={() => { onSelectSavedView(v); }}
              >
                <Bookmark size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
                <span>{v.name}</span>
              </button>
              <button
                type="button"
                className="ghost sidebar-saved-action"
                aria-pressed={v.important}
                aria-label={v.important ? "Remove saved view from Favorites" : "Make files in this view Favorites"}
                title={v.important ? "Files in this view are Favorites. Click to stop." : "Make files in this view Favorites"}
                onClick={() => {
                  onToggleSavedViewImportant(v);
                }}
              >
                <Star size={14} strokeWidth={1.5} fill={v.important ? "currentColor" : "none"} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="ghost sidebar-saved-action"
                aria-label="Delete saved view"
                title="Delete saved view"
                onClick={() => {
                  onDeleteSavedView(v);
                }}
              >
                <X size={14} strokeWidth={1.5} aria-hidden="true" />
              </button>
            </div>
          ))}
        </>
      )}

      {tags.length > 0 && (
        <button onClick={onOpenTags}>
          <TagIcon size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
          <span>Tags</span>
        </button>
      )}

      <div className="spacer" />
      <button onClick={onOpenHistory}>
        <History size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>History</span>
      </button>
      <button
        aria-current={current("settings")}
        onClick={() => {
          onNavigate({ view: "settings", folderId: null, flat: false });
        }}
      >
        <Settings size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Settings</span>
      </button>
      <button onClick={onLock} title="Lock (L)">
        <Lock size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
        <span>Lock</span>
      </button>
      {onQuit && (
        <button onClick={onQuit}>
          <Power size={16} strokeWidth={1.5} className="icon" aria-hidden="true" />
          <span>Quit</span>
        </button>
      )}
    </nav>
  );
}

export function currentJob(jobs: readonly BatchJob[]): { job: BatchJob; more: number } | null {
  const job = jobs.find((j) => j.status === "running") ?? jobs[0];
  return job ? { job, more: jobs.length - 1 } : null;
}

export function jobProgressText(job: BatchJob): string {
  const started = job.origin ? `, started on ${job.origin}` : "";
  const paused = job.paused === true ? ", paused because the site asked to slow down" : "";
  if (job.kind === "import" && job.total === 0) return `${job.label}${started}: reading the page${paused}`;
  const progress = job.kind === "export" ? `${String(job.done)}%` : `${formatCount(job.done)} / ${formatCount(job.total)}`;
  return `${job.label}${started}: ${progress}${paused}`;
}

const MAX_STATUS_NAME = 32;

function shortName(name: string): string {
  return name.length <= MAX_STATUS_NAME ? name : `${name.slice(0, 18)}…${name.slice(-12)}`;
}

export function uploadProgressText({ name: fullName, sent, size, position, count }: UploadProgress): string {
  const name = shortName(fullName);
  const place = count > 1 ? ` (${String(position)} of ${String(count)})` : "";
  if (sent >= size) return `Saving ${name}${place}`;
  return `Uploading ${name}${place}: ${formatBytes(sent)} / ${formatBytes(size)}`;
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
  onNavigate: (nav: Nav) => void;
  onViewMode: (mode: "grid" | "list") => void;
  onSort: (field: SortField, desc: boolean) => void;
  onReshuffle: () => void;
  onToggleSidebar: () => void;
  onFlat: (flat: boolean) => void;
  onUpload: ((files: File[]) => void) | null;
  onImportLinks: (() => void) | null;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onSearch: (query: string) => void;
  onSavedViewCreated: () => void;
}

const TITLES: Record<Place, string> = {
  folder: "Google Drive",
  all: "All files",
  recent: "Recent",
  important: "Favorites",
  archive: "Archive",
  trash: "Drive trash",
  settings: "Settings",
  duplicates: "Duplicates",
  projects: "Projects",
  project_editor: "Project editor",
  zip: "Zip archive",
};

export function TopBar(props: TopBarProps) {
  const { nav, crumbs, viewMode, sortField, sortDesc } = props;
  const [sortOpen, setSortOpen] = useState(false);
  const uploadInput = useRef<HTMLInputElement>(null);
  const browsing = isLibraryView(nav.view);
  const target = { dragType: props.dragType, onDropOnFolder: props.onDropOnFolder, onDropFiles: props.onDropFiles };
  const inFolder = nav.view === "folder" || nav.view === "archive";
  const onDrive = inFolder && crumbs[0]?.source === "drive";

  return (
    <header className="topbar">
      <button
        className="ghost icon-btn"
        aria-label="Toggle sidebar"
        aria-pressed={props.sidebarVisible}
        title="Toggle sidebar (\)"
        onClick={props.onToggleSidebar}
      >
        <PanelLeft size={16} strokeWidth={1.5} aria-hidden="true" />
      </button>
      {browsing && (
        <div className="history-buttons">
          <button
            className="ghost icon-btn"
            aria-label="Undo"
            title="Undo (Ctrl+Z)"
            disabled={!props.canUndo}
            onClick={props.onUndo}
          >
            <Undo2 size={16} strokeWidth={1.5} aria-hidden="true" />
          </button>
          <button
            className="ghost icon-btn"
            aria-label="Redo"
            title="Redo (Ctrl+Y)"
            disabled={!props.canRedo}
            onClick={props.onRedo}
          >
            <Redo2 size={16} strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>
      )}
      <div className="crumbs" aria-label="Path">
        <button
          onClick={() => {
            if (onDrive && crumbs[0]) props.onNavigate({ view: "folder", folderId: crumbs[0].id, flat: false });
            else props.onNavigate({ view: nav.view === "folder" ? "all" : nav.view, folderId: null, flat: nav.flat });
          }}
        >
          {onDrive ? "Google Drive" : TITLES[nav.view]}
        </button>
        {inFolder &&
          (onDrive ? crumbs.slice(1) : crumbs).map((c) => (
            <span key={c.id} style={{ display: "contents" }}>
              <span className="sep" aria-hidden="true">
                <ChevronRight size={14} strokeWidth={1.5} />
              </span>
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
          onSavedViewCreated={props.onSavedViewCreated}
        />
      )}

      {browsing && (
        <div className="toolbar">
          {props.onUpload && (
            <>
              <button
                title="Upload images, videos, or zips into this folder (or drop them here)"
                onClick={() => {
                  uploadInput.current?.click();
                }}
              >
                Upload
              </button>
              <input
                ref={uploadInput}
                type="file"
                multiple
                accept={UPLOAD_ACCEPT}
                hidden
                aria-label="Files to upload"
                onChange={(e) => {
                  const files = [...(e.currentTarget.files ?? [])];
                  e.currentTarget.value = "";
                  if (files.length > 0) props.onUpload?.(files);
                }}
              />
            </>
          )}
          {props.onImportLinks && (
            <button title="Save the photos and videos from a link" onClick={props.onImportLinks}>
              Import link
            </button>
          )}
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
          <div className="segmented" role="group" aria-label="Layout">
            {(["grid", "list"] as const).map((mode) => (
              <button
                key={mode}
                aria-pressed={viewMode === mode}
                onClick={() => {
                  props.onViewMode(mode);
                }}
              >
                {mode === "grid" ? "Grid" : "List"}
              </button>
            ))}
          </div>
          <div className="menu">
            <button
              aria-haspopup="menu"
              aria-expanded={sortOpen}
              onClick={() => {
                setSortOpen((open) => !open);
              }}
            >
              <span>Sort: {SORT_LABELS[sortField]}</span>
              {sortDesc ? (
                <ArrowDown size={14} strokeWidth={1.5} aria-hidden="true" />
              ) : (
                <ArrowUp size={14} strokeWidth={1.5} aria-hidden="true" />
              )}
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
                    <Check
                      size={14}
                      strokeWidth={1.5}
                      className="icon-sm"
                      style={{ visibility: field === sortField ? "visible" : "hidden" }}
                      aria-hidden="true"
                    />
                    <span>{SORT_LABELS[field]}</span>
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
                  <Check
                    size={14}
                    strokeWidth={1.5}
                    className="icon-sm"
                    style={{ visibility: !sortDesc ? "visible" : "hidden" }}
                    aria-hidden="true"
                  />
                  <span>Ascending</span>
                </button>
                <button
                  role="menuitemradio"
                  aria-checked={sortDesc}
                  onClick={() => {
                    props.onSort(sortField, true);
                    setSortOpen(false);
                  }}
                >
                  <Check
                    size={14}
                    strokeWidth={1.5}
                    className="icon-sm"
                    style={{ visibility: sortDesc ? "visible" : "hidden" }}
                    aria-hidden="true"
                  />
                  <span>Descending</span>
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

export interface ActiveUpload {
  id: number;
  progress: UploadProgress;
  cancel: () => void;
}

function UploadRow({ progress, cancel }: ActiveUpload) {
  return (
    <span className="statusbar-group">
      <span title={progress.name}>{uploadProgressText(progress)}</span>
      <progress aria-label={`Upload of ${progress.name}`} value={progress.sent} max={Math.max(1, progress.size)} />
      <button type="button" className="status-warn" onClick={cancel}>
        Cancel upload
      </button>
    </span>
  );
}

function UploadStatus({ uploads }: { uploads: readonly ActiveUpload[] }) {
  const [open, setOpen] = useState(false);
  const [only] = uploads;
  if (!only) return null;
  if (uploads.length === 1) return <UploadRow {...only} />;
  const sent = uploads.reduce((sum, u) => sum + u.progress.sent, 0);
  const size = uploads.reduce((sum, u) => sum + u.progress.size, 0);
  return (
    <span className="menu statusbar-group">
      <button
        type="button"
        className="status-toggle"
        aria-expanded={open}
        onClick={() => {
          setOpen((shown) => !shown);
        }}
      >
        {uploads.length} uploads: {formatBytes(sent)} / {formatBytes(size)}
        {open ? (
          <ChevronDown size={14} strokeWidth={1.5} aria-hidden="true" />
        ) : (
          <ChevronUp size={14} strokeWidth={1.5} aria-hidden="true" />
        )}
      </button>
      <progress aria-label="All uploads" value={sent} max={Math.max(1, size)} />
      {open && (
        <div className="menu-panel upload-panel" role="group" aria-label="Uploads">
          {uploads.map((upload) => (
            <UploadRow key={upload.id} {...upload} />
          ))}
        </div>
      )}
    </span>
  );
}

interface StatusBarProps {
  uploads: readonly ActiveUpload[];
  total: number;
  selected: number;
  selectedBytes: number;
  status: Status | null;
  drive: DriveStatus | null;
  autoAdvance?: boolean | undefined;
  onToggleAutoAdvance?: (() => void) | undefined;
  onShowErrors: () => void;
  onCancelJob?: (jobId: string) => void;
  onToggleLocalSync?: (paused: boolean) => void;
}

export function driveProblemText(drive: Pick<DriveStatus, "blocked_by" | "last_error" | "waiting">): string | null {
  const waiting = drive.waiting > 0 ? `, ${formatCount(drive.waiting)} waiting` : "";
  if (drive.blocked_by === "full") return `Google Drive is full${waiting}`;
  if (drive.blocked_by === "sign_in") return `Sign in to Google Drive again in Settings${waiting}`;
  return drive.last_error ? `Google Drive offline${waiting}` : null;
}

export function unsavedText(names: string[]): string {
  const [first] = names;
  return names.length === 1 && first !== undefined
    ? `${shortName(first)} isn't on Google Drive`
    : `${formatCount(names.length)} files aren't on Google Drive`;
}

export function StatusBar({
  uploads,
  total,
  selected,
  selectedBytes,
  status,
  drive,
  autoAdvance,
  onToggleAutoAdvance,
  onShowErrors,
  onCancelJob,
  onToggleLocalSync,
}: StatusBarProps) {
  const localSync = status?.local_sync;
  let work = "";
  const current = currentJob(status?.active_jobs ?? []);
  if (status && !current) {
    if (status.scanning > 0) work = "Looking for files…";
    else if (status.pending > 0) work = `Indexing, ${formatCount(status.pending)} waiting`;
    else if (status.background_jobs > 0) work = `Making previews, ${formatCount(status.background_jobs)} waiting`;
  }
  const driveProblem = drive?.connected ? driveProblemText(drive) : null;
  const syncing = !current && !work && drive?.connected === true && !driveProblem && drive.waiting > 0;
  const showLocalSync =
    !current && !work && !syncing && localSync !== undefined && localSync !== null && (localSync.paused || localSync.remaining_files > 0);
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
      <UploadStatus uploads={uploads} />
      {current && (
        <span className="statusbar-group">
          <span>
            {jobProgressText(current.job)}
            {current.more > 0 ? ` · ${formatCount(current.more)} more queued` : ""}
          </span>
          <progress value={current.job.done} max={Math.max(1, current.job.total)} />
          {onCancelJob && (
            <button
              type="button"
              className="status-warn"
              onClick={() => {
                onCancelJob(current.job.id);
              }}
            >
              Cancel
            </button>
          )}
        </span>
      )}
      {status && status.errors > 0 && (
        <button className="status-warn" onClick={onShowErrors}>
          {formatCount(status.errors)} file{status.errors === 1 ? "" : "s"} couldn't be read
        </button>
      )}
      {work && <span>{work}</span>}
      {driveProblem && <span className="warning">{driveProblem}</span>}
      {syncing && <span>Syncing, {formatCount(drive.waiting)} waiting</span>}
      {showLocalSync && (
        <span className="statusbar-group">
          <span>
            {localSync.paused
              ? `Local copies paused, ${formatCount(localSync.remaining_files)} left`
              : localSync.low_space
                ? `Local copies stopped: the drive is almost full, ${formatCount(localSync.remaining_files)} left`
                : `Keeping files local, ${formatCount(localSync.remaining_files)} left (${formatBytes(localSync.remaining_bytes)})`}
          </span>
          {onToggleLocalSync && (
            <button
              type="button"
              className="status-warn"
              onClick={() => {
                onToggleLocalSync(!localSync.paused);
              }}
            >
              {localSync.paused ? "Resume" : "Pause"}
            </button>
          )}
        </span>
      )}
      {drive?.connected && drive.unsaved.length > 0 && (
        <span className="warning" title={drive.unsaved.join("\n")}>
          {unsavedText(drive.unsaved)}
        </span>
      )}
      {!current && !work && !syncing && !showLocalSync && drive?.connected && !drive.indexed && !drive.last_error && (
        <span>Reading Google Drive…</span>
      )}
      {autoAdvance !== undefined && onToggleAutoAdvance && (
        <button
          className="status-toggle"
          aria-pressed={autoAdvance}
          onClick={onToggleAutoAdvance}
          title="After trashing, moving, or tagging, go to the next file (A)"
        >
          <span className="status-dot" aria-hidden="true" />
          <span>Auto-advance {autoAdvance ? "on" : "off"}</span>
        </button>
      )}
    </footer>
  );
}

interface HotbarProps {
  hasSelection: boolean;
  pinnedTags: PinnedTag[];
  activeTagIds: Set<number>;
  someTagIds: Set<number>;
  isImportant: boolean;
  onTogglePinnedTag: (slot: number) => void;
  onUnpin: (tagId: number) => void;
  onReorderPinned: (tagId: number, slot: number) => void;
  onToggleTagsPicker: () => void;
  onToggleImportant: () => void;
  onRename: () => void;
  onMove: () => void;
  onDownload: () => void;
  onExtract?: () => void;
  onExtractArchive?: () => void;
  canExtract?: boolean;
  onSplitPdfs?: () => void;
  onSplitPdfsArchive?: () => void;
  canSplitPdfs?: boolean;
  onTrash: () => void;
  onArchive?: () => void;
  canArchive?: boolean;
  onProject: () => void;
  openProjectName?: string | null | undefined;
  onHide: () => void;
}

const PIN_TYPE = "application/x-triptych-pin";

export function Hotbar(props: HotbarProps) {
  return (
    <div className="hotbar" role="toolbar" aria-label="Actions">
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
        className="accent-toggle"
        aria-label="Favorite"
        aria-pressed={props.isImportant}
        onClick={props.onToggleImportant}
        disabled={!props.hasSelection}
        title="Toggle Favorite (F)"
      >
        <Star
          size={15}
          strokeWidth={1.5}
          className="icon"
          fill={props.isImportant ? "currentColor" : "none"}
          aria-hidden="true"
        />
        <kbd>F</kbd>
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
        onClick={props.onDownload}
        disabled={!props.hasSelection}
        title="Download to this computer (D)"
      >
        Download<kbd>D</kbd>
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

      {props.canSplitPdfs && props.onSplitPdfs && (
        <button
          onClick={props.onSplitPdfs}
          disabled={!props.hasSelection}
          title="Save each page of the selected pdfs as an image in a new folder"
        >
          Pages to images
        </button>
      )}

      {props.canSplitPdfs && props.canArchive && props.onSplitPdfsArchive && (
        <button
          onClick={props.onSplitPdfsArchive}
          disabled={!props.hasSelection}
          title="Save each page of the selected pdfs as an image, then move the pdfs to the Archive folder"
        >
          Pages to images + archive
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
        onClick={props.onProject}
        disabled={!props.hasSelection}
        title={props.openProjectName ? `Add to ${props.openProjectName} (P)` : "Add to open project (P)"}
      >
        {props.openProjectName ? `+ ${props.openProjectName}` : "Project"}<kbd>P</kbd>
      </button>
      <button
        className="danger"
        onClick={props.onTrash}
        disabled={!props.hasSelection}
        title="Move to trash (Del)"
      >
        Trash<kbd>Del</kbd>
      </button>


      <span className="spacer" />

      <button className="ghost icon-btn" aria-label="Hide hotbar" title="Hide hotbar (H)" onClick={props.onHide}>
        <ChevronDown size={16} strokeWidth={1.5} aria-hidden="true" />
      </button>
    </div>
  );
}

interface ViewerBarProps {
  position: string;
  isVideo: boolean;
  showInfo: boolean;
  showFilmstrip: boolean;
  showNeighbors: boolean;
  skipFit: boolean;
  loop: boolean;
  muted: boolean;
  onClose: () => void;
  onInfo: () => void;
  onFilmstrip: () => void;
  onNeighbors: () => void;
  onSkipFit: () => void;
  onLoop: () => void;
  onMute: () => void;
}

export function ViewerBar(props: ViewerBarProps) {
  return (
    <div className="viewer-bar" role="toolbar" aria-label="Viewer">
      <button className="ghost" onClick={props.onClose} title="Back to the grid (Esc)">
        <ArrowLeft size={16} strokeWidth={1.5} aria-hidden="true" />
        <span>Back</span>
      </button>
      <span className="viewer-count">{props.position}</span>
      <span className="spacer" />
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
      <button
        aria-pressed={props.showNeighbors}
        onClick={props.onNeighbors}
        title="Show the previous and next files beside this one when they fit (N)"
      >
        Prev / Next
      </button>
      {props.showNeighbors && (
        <button
          aria-pressed={props.skipFit}
          onClick={props.onSkipFit}
          title="Skip to a neighbor that fits when the adjacent one is too wide"
        >
          Skip to fit
        </button>
      )}
      <button aria-pressed={props.showFilmstrip} onClick={props.onFilmstrip} title="Show thumbnails of the other files (S)">
        Thumbnails
      </button>
      <button aria-pressed={props.showInfo} onClick={props.onInfo} title="Show file info">
        Info
      </button>
    </div>
  );
}

export function HotbarTab({ onShow }: { onShow: () => void }) {
  return (
    <div className="hotbar-tab">
      <button className="ghost" aria-label="Show hotbar" title="Show hotbar (H)" onClick={onShow}>
        <ChevronUp size={14} strokeWidth={1.5} aria-hidden="true" />
        <span>Hotbar</span>
        <kbd>H</kbd>
      </button>
    </div>
  );
}
