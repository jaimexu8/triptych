export type View = "folder" | "all" | "recent" | "important" | "archive";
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
  tag_count: number;
}

export interface MediaItem {
  kind: "media";
  key: string;
  id: number;
  name: string;
  type: "image" | "video" | "zip" | "pdf" | "other";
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
  archived?: boolean;
  defer_load?: boolean;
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
  archive_folder_id: number | null;
  indexed: boolean;
  synced_at: number | null;
  last_error: string | null;
  waiting: number;
  unsaved: string[];
  blocked_by: "full" | "sign_in" | null;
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
  tag_details?: {
    id: number;
    name: string;
    path?: string;
    color: string | null;
    parent_id: number | null;
    /** @deprecated use parent_id */
    group_id?: number | null;
    group_name?: string | null;
  }[];
  important: boolean;
  important_direct?: boolean;
  important_via_folder?: boolean;
  important_via_tag?: boolean;
  importance_reason: string | null;
  view: "image" | "display" | "video" | "stream" | "pdf" | "none";
  pages?: PdfPage[] | null;
}

export interface PdfPage {
  w: number;
  h: number;
}

export interface FolderPreview {
  samples: MediaItem[];
  more: number;
  counts: Record<"image" | "video" | "zip" | "pdf" | "other", number>;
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
  filmstrip_visible: boolean;
  filmstrip_collapsed: boolean;
  focus_neighbors: boolean;
  focus_neighbor_skip_fit: boolean;
  video_loop: boolean;
  video_muted: boolean;
  auto_advance: boolean;
  auto_advance_trash: boolean;
  auto_advance_move: boolean;
  auto_advance_tag: boolean;
  hotkeys: Record<string, string>;
  recent_move_targets: number[];
  drive_poll_seconds: number;
  local_export_dir: string;
  drive_export_folder: string;
  import_folder: string;
  performance: "reserve" | "throughput";
}

interface DuplicateCopy {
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

interface DuplicateGroup {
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
  parent_id: number | null;
  /** @deprecated use parent_id */
  group_id?: number | null;
  color: string | null;
  custom_color: string | null;
  exclusive?: boolean;
  pinned_slot: number | null;
  implies_important: boolean;
  media_count: number;
  direct_count?: number;
  total_count?: number;
  children?: Tag[];
}

export interface PinnedTag {
  slot: number;
  tag: Pick<Tag, "id" | "name" | "parent_id" | "path" | "color" | "pinned_slot" | "implies_important">;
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

export interface BatchJob {
  id: string;
  kind: "tag" | "important" | "move" | "copy" | "trash" | "batch_rename" | "archive" | "extract" | "pdf_pages" | "import" | "export";
  label: string;
  status: "queued" | "running" | "completed" | "cancelled" | "failed";
  done: number;
  total: number;
  paused?: boolean;
  resumed?: boolean;
  batch_id: string;
  error: string | null;
  result: ExtractResult | PdfPagesResult | ImportResult | null;
  origin: string | null;
  created_at: number;
  updated_at: number;
}

export interface ImportResult {
  folders: string[];
  imported: number;
  skipped: number;
  failed: string[];
}

export interface PdfPagesResult {
  converted: { media_id: number; folder_name: string; pages: number }[];
  failed: string[];
  archive_failed: string[];
}

export interface ExtractResult {
  extracted: { media_id: number; folder_name: string; files: number }[];
  failed: string[];
  archive_failed: string[];
}

export interface Status {
  generation: number;
  pending: number;
  errors: number;
  indexed: number;
  scanning: number;
  background_jobs: number;
  active_jobs?: BatchJob[];
  local_sync?: LocalSyncProgress | null;
}

export interface LocalSyncProgress {
  remaining_files: number;
  remaining_bytes: number;
  active: number;
  done_files: number;
  done_bytes: number;
  paused: boolean;
  low_space: boolean;
  last_error: string | null;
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
  importance: "Favorite",
};

export interface Targets {
  media_ids: number[];
  folder_ids: number[];
}

export interface ProjectPanelGeometry {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface CustomLayout {
  id: number;
  name: string;
  panels: ProjectPanelGeometry[];
  created_at: number;
}

export interface ProjectPanelMedia {
  id: number;
  name: string;
  type: string;
  ext: string;
  duration: number | null;
  width: number | null;
  height: number | null;
  has_thumb: boolean;
}

export type ProjectKind = "video" | "slides";

export interface ProjectClip {
  id: number;
  panel_id: number;
  position: number;
  media_id: number | null;
  media: ProjectPanelMedia | null;
  source_deleted: boolean;
  in_point: number;
  out_point: number | null;
  image_duration: number | null;
  muted: boolean;
  start: number;
  duration: number;
}

export type Rotation = 0 | 90 | 180 | 270;

export interface ProjectPanel {
  id: number;
  panel_index: number;
  geometry: ProjectPanelGeometry;
  media_id: number | null;
  media: ProjectPanelMedia | null;
  source_deleted: boolean;
  fit: "cover" | "contain" | null;
  focal_x: number;
  focal_y: number;
  rotation: Rotation;
  mirror: boolean;
  zoom: number;
  in_point: number | null;
  out_point: number | null;
  loop: boolean;
  unmuted: boolean;
  locked: boolean;
  rule: string | null;
  pick_order: "random" | "name" | "date" | "duration";
  manual_pick: boolean;
  clips: ProjectClip[];
  track_duration: number;
}

export interface AutoPlacePanelMatch {
  panel_index: number;
  rule: string;
  pick_order: string;
  match_count: number;
}

export interface AutoPlacePreview {
  panel_matches: AutoPlacePanelMatch[];
  max_full_slides: number;
  warnings: string[];
}

export interface ProjectSlideTrayItem {
  id: number;
  media_id: number;
  name: string;
  type: string;
  ext: string;
  has_thumb: boolean;
  position: number;
}

export interface ProjectSlide {
  id: number;
  position: number;
  layout_preset: string;
  custom_layout: ProjectPanelGeometry[] | null;
  duration_override: number | null;
  effective_duration: number;
  start: number;
  panels: ProjectPanel[];
  tray: ProjectSlideTrayItem[];
}

export interface Project {
  id: number;
  name: string;
  kind: ProjectKind;
  width: number;
  height: number;
  bg_color: string;
  gap: number;
  margin: number;
  default_fit: "cover" | "contain";
  default_image_duration: number;
  crossfade: number;
  created_at: number;
  updated_at: number;
  drive_file_id: string | null;
  total_duration: number;
  history: { can_undo: boolean; can_redo: boolean };
  slides: ProjectSlide[];
}

export interface ProjectSummary {
  id: number;
  name: string;
  kind: ProjectKind;
  width: number;
  height: number;
  bg_color: string;
  gap: number;
  margin: number;
  default_fit: "cover" | "contain";
  default_image_duration: number;
  crossfade: number;
  created_at: number;
  updated_at: number;
  drive_file_id: string | null;
  slides_count: number;
  first_thumb_media_id: number | null;
}

export interface ExportFormatsInfo {
  suggested: string;
  available: string[];
  has_video: boolean;
  total_slides: number;
}

export interface ExportJob {
  id: number;
  project_id: number;
  format: string;
  settings: Record<string, unknown>;
  status: "pending" | "running" | "completed" | "failed" | "cancelled";
  stage: "preparing" | "encoding" | "uploading" | null;
  progress: number;
  output_path: string | null;
  error: string | null;
  result: ExtractResult | null;
  created_at: number;
  updated_at: number;
}

export interface ExtractResult {
  extracted: { media_id: number; folder_name: string; files: number }[];
  failed: string[];
  archive_failed: string[];
}
