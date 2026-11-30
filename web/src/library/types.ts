export type View = "sources" | "folder" | "all" | "recent";
export type SortField =
  | "name"
  | "type"
  | "modified"
  | "size"
  | "duration"
  | "resolution"
  | "aspect"
  | "tags"
  | "random"
  | "taken"
  | "importance";

export interface FolderItem {
  kind: "folder";
  key: string;
  id: number;
  name: string;
  unavailable: boolean;
  important: boolean;
}

export interface MediaItem {
  kind: "media";
  key: string;
  id: number;
  name: string;
  type: "image" | "video" | "zip" | "other";
  ext: string;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  size_bytes: number;
  mtime: number;
  taken_at: number | null;
  status: "pending" | "ok" | "error" | "missing";
  error: string | null;
  folder_id: number | null;
  tag_count: number;
  important: boolean;
  location: "local" | "cloud" | "cached" | "pinned";
  has_thumb: boolean;
  is_duplicate?: boolean;
}

export type Item = FolderItem | MediaItem;

export interface Crumb {
  id: number;
  name: string;
  source: "local" | "drive";
}

export interface DriveStatus {
  connected: boolean;
  account: string | null;
  root_folder_id: number | null;
  indexed: boolean;
  synced_at: number | null;
  last_error: string | null;
  waiting: number;
  failed: number;
}

export interface BrowsePage {
  total: number;
  folders: number;
  media: number;
  offset: number;
  items: Item[];
  breadcrumb: Crumb[];
}

export interface BrowseParams {
  view: View;
  folder_id: number | null;
  flat: boolean;
  sort: SortField;
  desc: boolean;
  seed: number;
  search?: string | undefined;
}

export interface MediaInfo {
  id: number;
  name: string;
  path: string;
  rel_path: string;
  type: MediaItem["type"];
  ext: string;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  size_bytes: number;
  mtime: number;
  taken_at: number | null;
  camera: string | null;
  status: MediaItem["status"];
  error: string | null;
  folder_id: number | null;
  breadcrumb: Crumb[];
  tags: string[];
  tag_details?: { id: number; name: string; color: string | null; group_id: number | null; group_name: string | null }[];
  important: boolean;
  important_direct?: boolean;
  important_via_folder?: boolean;
  important_via_tag?: boolean;
  importance_reason: string | null;
  view: "image" | "display" | "video" | "stream" | "none";
}

export interface FolderPreview {
  samples: MediaItem[];
  more: number;
  counts: Record<"image" | "video" | "zip" | "other", number>;
  folders: number;
  bytes: number;
  total: number;
}

export interface ReelInfo {
  status: "source" | "pending" | "ready";
  duration_ms: number;
  clips?: { source_ms: number; clip_ms: number }[];
}

export interface Settings {
  auto_lock_minutes: number;
  hover_previews: boolean;
  reel_clip_ms: number;
  reel_max_clips: number;
  premake_reels: boolean;
  sidebar_visible: boolean;
  hotbar_visible: boolean;
  view_mode: "grid" | "list";
  thumb_size: number;
  sort_field: SortField;
  sort_desc: boolean;
  list_columns: ListColumns;
  focus_info_visible: boolean;
  video_loop: boolean;
  video_muted: boolean;
  auto_advance: boolean;
  auto_advance_trash: boolean;
  auto_advance_move: boolean;
  auto_advance_tag: boolean;
  hotkeys: Record<string, string>;
  recent_move_targets: number[];
  drive_poll_seconds: number;
}

export interface DuplicateCopy {
  id: number;
  name: string;
  path: string;
  rel_path: string;
  source: string;
  mtime: number;
  size_bytes: number;
  important: boolean;
  folder_id: number | null;
  tags: string[];
}

export interface DuplicateGroup {
  content_hash: string;
  size_bytes: number;
  wasted_bytes: number;
  sample_media_id: number;
  copies: DuplicateCopy[];
}

export interface DuplicatesData {
  groups: DuplicateGroup[];
  total_groups: number;
  total_wasted_bytes: number;
}

export interface Tag {
  id: number;
  name: string;
  path: string;
  group_id: number | null;
  color: string | null;
  custom_color: string | null;
  pinned_slot: number | null;
  implies_important: boolean;
  media_count: number;
}

export interface TagGroup {
  id: number;
  name: string;
  parent_id: number | null;
  color: string | null;
  exclusive: boolean;
  implies_important: boolean;
  tag_count: number;
}

export interface PinnedTag {
  slot: number;
  tag: Pick<Tag, "id" | "name" | "group_id" | "color" | "pinned_slot" | "implies_important">;
}

export interface SavedView {
  id: number;
  name: string;
  query: string;
  important: boolean;
  created_at: number;
}

export interface ActionBatch {
  batch_id: string;
  action: string;
  description: string;
  item_count: number;
  at: number;
  undone: boolean;
}

export interface FolderEntry {
  id: number;
  name: string;
  rel_path: string;
  parent_id: number | null;
  source: "local" | "drive";
  local_folder_id: number;
  host_path: string;
}

export interface ListColumns {
  order?: string[];
  widths?: Record<string, number>;
  hidden?: string[];
}

export interface Status {
  generation: number;
  pending: number;
  errors: number;
  indexed: number;
  scanning: number;
  background_jobs: number;
}

export interface Source {
  id: number;
  path: string;
  read_only: boolean;
  tags_location: "folder" | "central";
  state: "new" | "scanning" | "ready" | "unavailable";
  last_scan_at: number | null;
  files: number;
  pending: number;
  errors: number;
  root_folder_id: number | null;
}

export const SORT_LABELS: Record<SortField, string> = {
  name: "Name",
  type: "Type",
  modified: "Date modified",
  size: "File size",
  duration: "Duration",
  resolution: "Resolution",
  aspect: "Aspect ratio",
  tags: "Tag count",
  random: "Random",
  taken: "Date taken",
  importance: "Importance",
};

export interface Targets {
  media_ids: number[];
  folder_ids: number[];
}
