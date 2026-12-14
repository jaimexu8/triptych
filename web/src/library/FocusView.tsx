import { type RefObject, useEffect, useRef, useState } from "react";
import { Check, Star, X } from "lucide-react";
import { getJson, send, toQuery } from "../api";
import { markActive } from "../activity";
import { loadFolderPreview, previewSummary } from "./FolderPopover";
import { formatBytes, formatDate, formatDuration } from "./format";
import { Loading } from "./Loading";
import { PdfPages } from "./PdfPages";
import { BROWSER_IMAGE, BROWSER_VIDEO, fileUrl, thumbUrl } from "./media";
import { isFocusableMedia, stepMedia } from "./mediaSequence";
import { type Box, fitContain, pickNeighbor, type NeighborSlot } from "./neighborLayout";
import type { PagedList } from "./pagedList";
import { AHEAD, BEHIND, type Direction, preloadable, preloader, preloadOrder } from "./preload";
import { matchTagQuery, tagDisplayPath } from "./tagTree";
import type { BrowsePage, FolderPreview, MediaInfo, MediaItem, PdfPage, Tag } from "./types";

interface Props {
  list: PagedList;
  index: number;
  mediaIndices?: number[];
  showInfo: boolean;
  loop: boolean;
  muted: boolean;
  neighbors?: boolean;
  skipFit?: boolean;
  version?: number;
  tags?: Tag[];
  onToggleTag?: ((mediaId: number, tagId: number) => Promise<void>) | undefined;
  onToggleImportant?: ((mediaId: number, important: boolean) => Promise<void>) | undefined;
  onTagCreated?: ((tag: Tag) => void) | undefined;
  onOpenZip?: ((mediaId: number) => void) | undefined;
  onSelect?: ((index: number) => void) | undefined;
  onVideo: (video: HTMLVideoElement | null) => void;
}

export function mediaSource(info: MediaInfo): string {
  const id = String(info.id);
  if (info.view === "display") return `/api/media/${id}/display`;
  if (info.view === "stream") return `/api/media/${id}/stream`;
  return fileUrl(info.id);
}

function neighborCandidates(list: PagedList, idxs: number[], from: number, dir: -1 | 1): { item: MediaItem; index: number }[] {
  const out: { item: MediaItem; index: number }[] = [];
  let cur = from;
  let stepsLeft = idxs.length;
  while (stepsLeft > 0) {
    stepsLeft -= 1;
    const next = stepMedia(idxs, cur, dir);
    if (next === null || next === from) break;
    const item = list.item(next);
    if (isFocusableMedia(item)) out.push({ item, index: next });
    cur = next;
  }
  return out;
}

export function FocusView({
  list,
  index,
  mediaIndices: mediaIdxs = [],
  showInfo,
  loop,
  muted,
  neighbors = false,
  skipFit = false,
  version = 0,
  tags = [],
  onToggleTag,
  onToggleImportant,
  onTagCreated,
  onOpenZip,
  onSelect,
  onVideo,
}: Props) {
  const item = list.item(index);
  const idxs =
    mediaIdxs.length > 0
      ? mediaIdxs
      : Array.from({ length: list.total }, (_, i) => i).filter((i) => isFocusableMedia(list.item(i)));

  const lastIndex = useRef(index);
  const direction = useRef<Direction>(1);

  useEffect(() => {
    if (index !== lastIndex.current) direction.current = index > lastIndex.current ? 1 : -1;
    lastIndex.current = index;
    list.ensure(Math.max(0, index - BEHIND), index + AHEAD);
    const ids = preloadOrder(index, direction.current, list.total)
      .map((i) => list.item(i))
      .filter(preloadable)
      .map((m) => m.id);
    if (item?.kind === "media") preloader.want(item.id, ids);
  }, [list, index, item]);

  useEffect(
    () => () => {
      preloader.clear();
    },
    [],
  );

  if (!item) return <div className="focus" />;
  return (
    <div className="focus">
      {item.kind === "folder" ? (
        <FolderSheet key={item.key} folderId={item.id} name={item.name} version={version} />
      ) : (
        <MediaStage
          key={item.key}
          item={item}
          showInfo={showInfo}
          loop={loop}
          muted={muted}
          prevCandidates={neighbors ? neighborCandidates(list, idxs, index, -1) : []}
          nextCandidates={neighbors ? neighborCandidates(list, idxs, index, 1) : []}
          skipFit={skipFit}
          tags={tags}
          onToggleTag={onToggleTag}
          onToggleImportant={onToggleImportant}
          onTagCreated={onTagCreated}
          onOpenZip={onOpenZip}
          onSelectIndex={(i) => {
            onSelect?.(i);
          }}
          onVideo={onVideo}
        />
      )}
    </div>
  );
}

const LETTER_PAGE: Box = { w: 612, h: 792 };

function dimensions(item: MediaItem | undefined): Box | null {
  if (item?.status !== "ok" || (item.type !== "image" && item.type !== "video" && item.type !== "pdf")) return null;
  if (item.width && item.height) return { w: item.width, h: item.height };
  return item.type === "pdf" ? LETTER_PAGE : null;
}

function usePdfPages(item: MediaItem): PdfPage[] | null {
  const [pages, setPages] = useState<PdfPage[] | null>(() => preloader.info(item.id)?.pages ?? null);
  useEffect(() => {
    if (item.type !== "pdf") return;
    let cancelled = false;
    getJson<MediaInfo>(`/api/media/${String(item.id)}`)
      .then((loaded) => {
        preloader.remember(loaded);
        if (!cancelled) setPages(loaded.pages ?? null);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [item.id, item.type]);
  return pages;
}

function useContentSize(ref: RefObject<HTMLElement | null>): Box | null {
  const [size, setSize] = useState<Box | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setSize({ w: entry.contentRect.width, h: entry.contentRect.height });
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, [ref]);
  return size;
}

function neighborIsLocal(item: MediaItem): boolean {
  return item.location === "local" || item.location === "pinned" || item.location === "cached";
}

function NeighborMedia({
  item,
  slot,
  label,
  muted,
  loop,
  onClick,
}: {
  item: MediaItem;
  slot: NeighborSlot;
  label: string;
  muted: boolean;
  loop: boolean;
  onClick: () => void;
}) {
  const pages = usePdfPages(item);
  if (item.type === "pdf") {
    return (
      <div
        role="button"
        tabIndex={0}
        className="focus-neighbor pdf"
        aria-label={`${label}: ${item.name}`}
        title={item.name}
        style={{ width: slot.box.w, height: slot.box.h }}
        onClick={onClick}
        onKeyDown={(e) => {
          if (e.key === "Enter") onClick();
        }}
      >
        {pages ? (
          <PdfPages mediaId={item.id} pages={pages} width={slot.box.w} />
        ) : item.has_thumb ? (
          <img src={thumbUrl(item)} alt="" draggable={false} />
        ) : (
          <span className="placeholder">{item.ext}</span>
        )}
      </div>
    );
  }
  const localVideo = item.type === "video" && neighborIsLocal(item) && BROWSER_VIDEO.has(item.ext);
  const full = item.type === "image" && !item.defer_load && BROWSER_IMAGE.has(item.ext);
  const src = preloader.imageUrl(item.id) ?? (full ? fileUrl(item.id) : item.has_thumb ? thumbUrl(item) : null);
  return (
    <button
      type="button"
      className={slot.crop ? "focus-neighbor crop" : "focus-neighbor"}
      aria-label={`${label}: ${item.name}`}
      title={item.name}
      style={{ width: slot.box.w, height: slot.box.h }}
      onClick={onClick}
    >
      {localVideo ? (
        <video src={fileUrl(item.id)} autoPlay muted={muted} loop={loop} playsInline draggable={false} />
      ) : src ? (
        <img src={src} alt="" draggable={false} />
      ) : (
        <span className="placeholder">{item.ext}</span>
      )}
    </button>
  );
}

function MediaStage({
  item,
  showInfo,
  loop,
  muted,
  prevCandidates,
  nextCandidates,
  skipFit,
  tags,
  onToggleTag,
  onToggleImportant,
  onTagCreated,
  onOpenZip,
  onSelectIndex,
  onVideo,
}: {
  item: MediaItem;
  showInfo: boolean;
  loop: boolean;
  muted: boolean;
  prevCandidates: { item: MediaItem; index: number }[];
  nextCandidates: { item: MediaItem; index: number }[];
  skipFit: boolean;
  onSelectIndex: (index: number) => void;
  tags: Tag[];
  onToggleTag?: ((mediaId: number, tagId: number) => Promise<void>) | undefined;
  onToggleImportant?: ((mediaId: number, important: boolean) => Promise<void>) | undefined;
  onTagCreated?: ((tag: Tag) => void) | undefined;
  onOpenZip?: ((mediaId: number) => void) | undefined;
  onVideo: (video: HTMLVideoElement | null) => void;
}) {
  const [info, setInfo] = useState<MediaInfo | null>(() => preloader.info(item.id) ?? null);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const stageSize = useContentSize(stageRef);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const reloadInfo = async () => {
    const loaded = await getJson<MediaInfo>(`/api/media/${String(item.id)}`).catch(() => null);
    if (loaded) preloader.remember(loaded);
    if (loaded && mounted.current) setInfo(loaded);
  };

  useEffect(() => {
    let cancelled = false;
    getJson<MediaInfo>(`/api/media/${String(item.id)}`)
      .then((loaded) => {
        preloader.remember(loaded);
        if (!cancelled) setInfo(loaded);
      })
      .catch(() => {
        if (!cancelled && !preloader.info(item.id)) setFailed(true);
      });
    void send("POST", `/api/media/${String(item.id)}/opened`).catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [item.id]);

  useEffect(() => {
    onVideo(video.current);
    return () => {
      onVideo(null);
    };
  }, [info, onVideo]);

  let stage: React.ReactNode = null;
  if (failed || item.status === "error") {
    stage = <p className="muted">{item.error ?? "This file can't be shown."}</p>;
  } else if (info?.view === "image" || info?.view === "display") {
    stage = (
      <img
        src={preloader.imageUrl(info.id) ?? mediaSource(info)}
        alt={info.name}
        onLoad={() => {
          setReady(true);
        }}
        onError={() => {
          setReady(true);
        }}
      />
    );
  } else if (info?.view === "video" || info?.view === "stream") {
    stage = (
      <video
        ref={video}
        src={mediaSource(info)}
        controls
        autoPlay
        loop={loop}
        muted={muted}
        playsInline
        poster={item.has_thumb ? thumbUrl(item) : undefined}
        onTimeUpdate={markActive}
        onLoadedData={() => {
          setReady(true);
        }}
        onError={() => {
          setReady(true);
        }}
      />
    );
  } else if (info?.view === "pdf") {
    const page = dimensions(item);
    stage = info.pages ? (
      <PdfPages
        mediaId={info.id}
        pages={info.pages}
        width={stageSize && page ? fitContain(page, stageSize).w : undefined}
        onFirstPage={() => {
          setReady(true);
        }}
      />
    ) : (
      <p className="muted">This pdf can't be shown.</p>
    );
  } else if (info?.type === "zip") {
    stage = (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 12 }}>
        <div className="placeholder" style={{ width: 240 }}>
          Zip archive
        </div>
        {onOpenZip && (
          <button
            type="button"
            onClick={() => {
              onOpenZip(info.id);
            }}
          >
            Open zip as folder
          </button>
        )}
      </div>
    );
  } else if (info) {
    stage = (
      <div className="placeholder" style={{ width: 240 }}>
        {info.ext}
      </div>
    );
  }

  const viewable =
    info !== null && info.view !== "none" && !(info.view === "pdf" && !info.pages) && !failed && item.status !== "error";
  const loading = !failed && item.status !== "error" && (info === null || (viewable && !ready));
  const current = dimensions(item);
  const shown = stageSize && current ? fitContain(current, stageSize) : null;
  const room = stageSize && shown ? (stageSize.w - shown.w) / 2 : 0;
  const prevPick =
    shown && (prevCandidates.length > 0 || nextCandidates.length > 0)
      ? pickNeighbor(
          prevCandidates.map((c) => dimensions(c.item)).filter((b): b is Box => b !== null),
          shown.h,
          room,
          skipFit,
        )
      : null;
  const nextPick =
    shown && (prevCandidates.length > 0 || nextCandidates.length > 0)
      ? pickNeighbor(
          nextCandidates.map((c) => dimensions(c.item)).filter((b): b is Box => b !== null),
          shown.h,
          room,
          skipFit,
        )
      : null;
  // Map pick indices back through candidates that had dimensions.
  const prevDimmed = prevCandidates.filter((c) => dimensions(c.item));
  const nextDimmed = nextCandidates.filter((c) => dimensions(c.item));
  const prevShown = prevPick ? prevDimmed[prevPick.index] : undefined;
  const nextShown = nextPick ? nextDimmed[nextPick.index] : undefined;
  const showNeighbors = Boolean(viewable && shown && (prevPick ?? nextPick));

  return (
    <>
      <div ref={stageRef} className="focus-stage">
        {showNeighbors && shown ? (
          <div className="focus-row">
            <div className="focus-side prev">
              {prevPick && prevShown && (
                <NeighborMedia
                  item={prevShown.item}
                  slot={prevPick.slot}
                  label="Previous"
                  muted={muted}
                  loop={loop}
                  onClick={() => {
                    onSelectIndex(prevShown.index);
                  }}
                />
              )}
            </div>
            <div
              className="focus-current"
              style={{ width: shown.w, height: item.type === "pdf" && stageSize ? stageSize.h : shown.h }}
            >
              {stage}
            </div>
            <div className="focus-side next">
              {nextPick && nextShown && (
                <NeighborMedia
                  item={nextShown.item}
                  slot={nextPick.slot}
                  label="Next"
                  muted={muted}
                  loop={loop}
                  onClick={() => {
                    onSelectIndex(nextShown.index);
                  }}
                />
              )}
            </div>
          </div>
        ) : (
          stage
        )}
        {loading && <Loading label="Loading…" />}
      </div>
      {showInfo && info && (
        <InfoPanel
          info={info}
          tags={tags}
          onToggleTag={async (tagId) => {
            await onToggleTag?.(info.id, tagId);
            if (mounted.current) await reloadInfo();
          }}
          onToggleImportant={async () => {
            await onToggleImportant?.(info.id, !info.important);
            if (mounted.current) await reloadInfo();
          }}
          onTagCreated={onTagCreated}
        />
      )}
    </>
  );
}

function InfoPanel({
  info,
  tags,
  onToggleTag,
  onToggleImportant,
  onTagCreated,
}: {
  info: MediaInfo;
  tags: Tag[];
  onToggleTag: (tagId: number) => Promise<void>;
  onToggleImportant: () => Promise<void>;
  onTagCreated?: ((tag: Tag) => void) | undefined;
}) {
  const [tagQuery, setTagQuery] = useState("");
  const [creating, setCreating] = useState(false);

  const rows: [string, string][] = [
    ["Path", info.path],
    ["Type", `${info.type} (${info.ext})`],
  ];
  if (info.width && info.height) rows.push(["Dimensions", `${String(info.width)} × ${String(info.height)}`]);
  if (info.duration_ms !== null) rows.push(["Duration", formatDuration(info.duration_ms)]);
  rows.push(["Size", formatBytes(info.size_bytes)]);
  if (info.taken_at !== null) rows.push(["Taken", formatDate(info.taken_at)]);
  rows.push(["Modified", formatDate(info.mtime)]);
  if (info.camera) rows.push(["Camera", info.camera]);
  if (info.error) rows.push(["Problem", info.error]);

  const activeTagIds = new Set(info.tag_details?.map((t) => t.id) ?? []);
  const matchingTags = matchTagQuery(tags, tagQuery);
  const exactMatch = tags.some((t) => t.name.toLowerCase() === tagQuery.trim().toLowerCase());

  const handleCreate = async () => {
    const name = tagQuery.trim();
    if (!name || exactMatch || creating) return;
    setCreating(true);
    try {
      const created = await send<Tag>("POST", "/api/tags", { name });
      onTagCreated?.(created);
      await onToggleTag(created.id);
      setTagQuery("");
    } finally {
      setCreating(false);
    }
  };

  const impReasonText = info.importance_reason ?? "";

  return (
    <aside className="focus-info" aria-label="File info">
      <div className="focus-info-head">
        <h2>{info.name}</h2>
        <button
          type="button"
          className="icon-btn accent-toggle"
          aria-label={info.important ? "Remove from favorites" : "Add to favorites"}
          aria-pressed={info.important}
          onClick={() => { void onToggleImportant(); }}
          title={info.important ? "Remove from favorites" : "Add to favorites"}
        >
          <Star size={16} strokeWidth={1.5} fill={info.important ? "currentColor" : "none"} aria-hidden="true" />
        </button>
      </div>
      {info.important && impReasonText && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--hl-text)", marginBottom: 12 }}>
          <Star size={12} strokeWidth={1.75} fill="currentColor" aria-hidden="true" />
          <span>{impReasonText}</span>
        </div>
      )}

      <dl>
        {rows.map(([k, v]) => (
          <div key={k} style={{ display: "contents" }}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>

      <div className="focus-info-section">
        <h3>Tags</h3>

        <div className="focus-info-tags">
          {info.tag_details && info.tag_details.length > 0 ? (
            info.tag_details.map((t) => (
              <span key={t.id} className="tag-badge active">
                {t.color && <span className="dot" style={{ background: t.color }} />}
                <span>{tagDisplayPath({ name: t.name, path: t.path ?? t.name })}</span>
                <button
                  type="button"
                  className="tag-badge-remove"
                  onClick={() => { void onToggleTag(t.id); }}
                  aria-label={`Remove tag ${t.name}`}
                  title="Remove tag"
                >
                  <X size={12} strokeWidth={1.75} aria-hidden="true" />
                </button>
              </span>
            ))
          ) : (
            <span className="muted" style={{ fontSize: 12 }}>No tags</span>
          )}
        </div>

        {tags
          .filter((p) => p.exclusive)
          .map((p) => {
            const children = tags.filter((t) => t.parent_id === p.id);
            if (children.length === 0) return null;
            return (
              <div key={p.id}>
                <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 6 }}>{p.name} (exclusive)</div>
                <div className="focus-info-tags">
                  {children.map((t) => {
                    const sel = activeTagIds.has(t.id);
                    return (
                      <button
                        key={t.id}
                        type="button"
                        className={`tag-badge ${sel ? "active" : ""}`}
                        onClick={() => { void onToggleTag(t.id); }}
                      >
                        {t.color && <span className="dot" style={{ background: t.color }} />}
                        <span>{t.name}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}

        <div style={{ display: "grid", gap: 6 }}>
          <input
            type="text"
            placeholder="Add tag"
            value={tagQuery}
            onChange={(e) => { setTagQuery(e.target.value); }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                if (exactMatch) {
                  const match = tags.find((t) => t.name.toLowerCase() === tagQuery.trim().toLowerCase());
                  if (match) {
                    void onToggleTag(match.id);
                    setTagQuery("");
                  }
                } else if (tagQuery.trim()) {
                  void handleCreate();
                }
              }
            }}
          />
          {tagQuery.trim() && (
            <div className="focus-info-suggestions">
              {matchingTags.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className={activeTagIds.has(t.id) ? "active" : undefined}
                  onClick={() => {
                    void onToggleTag(t.id);
                    setTagQuery("");
                  }}
                >
                  {t.color && <span className="dot" style={{ background: t.color }} />}
                  <span>{tagDisplayPath(t)}</span>
                  {activeTagIds.has(t.id) && <Check size={12} strokeWidth={1.75} style={{ marginLeft: "auto" }} aria-hidden="true" />}
                </button>
              ))}
              {!exactMatch && (
                <button
                  type="button"
                  className="primary"
                  onClick={() => {
                    void handleCreate();
                  }}
                  disabled={creating}
                >
                  Create "{tagQuery.trim()}"
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}

const SHEET_LIMIT = 300;

interface FolderTag {
  id: number;
  name: string;
  color: string | null;
}

function FolderSheet({ folderId, name, version }: { folderId: number; name: string; version: number }) {
  const [preview, setPreview] = useState<FolderPreview | null>(null);
  const [items, setItems] = useState<MediaItem[]>([]);
  const [folderTags, setFolderTags] = useState<FolderTag[]>([]);

  useEffect(() => {
    let cancelled = false;
    void getJson<{ tags: FolderTag[] }>(`/api/folders/${String(folderId)}`)
      .then((info) => {
        if (!cancelled) setFolderTags(info.tags);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [folderId, version]);

  useEffect(() => {
    let cancelled = false;
    void loadFolderPreview(folderId).then((p) => {
      if (!cancelled) setPreview(p);
    });
    const query = toQuery({ view: "folder", folder_id: folderId, flat: true, limit: SHEET_LIMIT });
    void getJson<BrowsePage>(`/api/browse?${query}`).then((page) => {
      if (!cancelled) setItems(page.items.filter((i): i is MediaItem => i.kind === "media"));
    });
    return () => {
      cancelled = true;
    };
  }, [folderId]);

  return (
    <div className="focus-stage">
      <div className="contact-sheet">
        <div className="sheet-head" style={{ aspectRatio: "auto", display: "block" }}>
          <strong>{name}</strong> {preview ? `· ${previewSummary(preview)}` : ""}
          {preview && preview.total > SHEET_LIMIT ? ` · showing ${String(SHEET_LIMIT)}` : ""}
          {folderTags.length > 0 && (
            <span className="folder-tags" aria-label="Folder tags">
              {folderTags.map((t) => (
                <span key={t.id} className="tag-badge active">
                  {t.color && <span className="dot" style={{ background: t.color }} />}
                  <span>{t.name}</span>
                </span>
              ))}
            </span>
          )}
        </div>
        {items.map((m) => (
          <div key={m.key}>{m.has_thumb ? <img src={thumbUrl(m)} alt="" /> : <span className="muted">{m.ext}</span>}</div>
        ))}
      </div>
    </div>
  );
}
