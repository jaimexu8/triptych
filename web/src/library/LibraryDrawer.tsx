import { useCallback, useEffect, useId, useRef, useState } from "react";
import { getJson } from "../api";
import { DRAG_TYPE } from "./drag";
import { requestThumbs, thumbUrl, wantsThumb } from "./media";
import { TagQueryInput } from "./TagQueryInput";
import type { BrowsePage, MediaItem, Status } from "./types";
import { LoadingInline } from "./Loading";

interface Props {
  mode: "video" | "slides";
  onAdd: (mediaIds: number[]) => Promise<boolean>;
  onPreviewMedia: (mediaId: number) => void;
}

type TypeFilter = "all" | "image" | "video";

const STATUS_POLL_MS = 2000;

function DrawerThumb({ item, failed, onFail }: { item: MediaItem; failed: boolean; onFail: () => void }) {
  if (item.has_thumb && !failed) {
    return <img src={thumbUrl(item)} alt="" loading="lazy" onError={onFail} />;
  }
  if (wantsThumb(item)) {
    return <span className="library-drawer-placeholder skeleton" aria-label="Loading preview" />;
  }
  return <span className="library-drawer-placeholder">{item.ext || item.type}</span>;
}

export function LibraryDrawer({ mode, onAdd, onPreviewMedia }: Props) {
  const [search, setSearch] = useState("");
  const [chosenFilter, setTypeFilter] = useState<TypeFilter>("all");
  const typeFilter: TypeFilter = mode === "slides" ? "image" : chosenFilter;
  const [items, setItems] = useState<MediaItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [failedThumbs, setFailedThumbs] = useState<Set<number>>(new Set());
  const [filling, setFilling] = useState(false);
  const searchId = useId();
  const generation = useRef(-1);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const queryKey = useRef({ search, typeFilter });
  queryKey.current = { search, typeFilter };

  const loadMedia = useCallback(async (cancelled: () => boolean, opts?: { quiet?: boolean }) => {
    const { search: q, typeFilter: filter } = queryKey.current;
    const parts: string[] = [];
    if (filter === "image") parts.push("type:image");
    else if (filter === "video") parts.push("type:video");
    if (q.trim()) parts.push(q.trim());
    try {
      const page = await getJson<BrowsePage>("/api/browse", {
        view: "all",
        flat: true,
        sort: "name",
        desc: false,
        seed: 0,
        offset: 0,
        limit: 200,
        search: parts.length > 0 ? parts.join(" ") : null,
      });
      if (cancelled()) return;
      const media = page.items.filter(
        (i): i is MediaItem => i.kind === "media" && (i.type === "image" || i.type === "video") && i.status !== "missing",
      );
      requestThumbs(media);
      setItems(media);
      if (!opts?.quiet) setLoading(false);
    } catch {
      if (!cancelled() && !opts?.quiet) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFailedThumbs(new Set());
    const timer = window.setTimeout(() => {
      void loadMedia(() => cancelled);
    }, 150);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [search, typeFilter, loadMedia]);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const next = await getJson<Status>("/api/status");
        if (cancelled) return;
        const changed = generation.current !== -1 && next.generation !== generation.current;
        generation.current = next.generation;
        if (!changed) return;
        if (!itemsRef.current.some((item) => wantsThumb(item))) return;
        await loadMedia(() => cancelled, { quiet: true });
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
  }, [loadMedia]);

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleFill = async () => {
    if (selectedIds.length === 0 || filling) return;
    setFilling(true);
    try {
      const ok = await onAdd(selectedIds);
      if (ok) setSelectedIds([]);
    } finally {
      setFilling(false);
    }
  };

  return (
    <aside className="library-drawer" aria-label="Library media">
      <div className="library-drawer-head">
        <label htmlFor={searchId} className="sr-only">
          Filter library
        </label>
        <TagQueryInput
          id={searchId}
          placeholder="Filter library (e.g. tag:beach or tag:Trips/beach)…"
          value={search}
          onChange={setSearch}
        />
        {mode === "slides" ? (
          <p className="library-drawer-note">Slides use images only.</p>
        ) : (
          <div className="library-drawer-filters" role="group" aria-label="Media type filter">
            {(["all", "image", "video"] as const).map((t) => (
              <button
                key={t}
                type="button"
                aria-pressed={typeFilter === t}
                onClick={() => {
                  setTypeFilter(t);
                }}
              >
                {t === "all" ? "All" : t === "image" ? "Images" : "Videos"}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="library-drawer-grid">
        {loading ? (
          <div className="library-drawer-empty">
            <LoadingInline label="Loading media…" />
          </div>
        ) : items.length === 0 ? (
          <div className="library-drawer-empty">No matching media</div>
        ) : (
          items.map((item) => {
            const selected = selectedIds.includes(item.id);
            return (
              <button
                key={item.key}
                type="button"
                className="library-drawer-tile"
                aria-pressed={selected}
                aria-label={`${item.name}${selected ? " (selected)" : ""}`}
                data-media-id={item.id}
                draggable
                title={`${item.name} (double-click to preview)`}
                onClick={() => {
                  toggleSelect(item.id);
                }}
                onDoubleClick={() => {
                  onPreviewMedia(item.id);
                }}
                onDragStart={(e) => {
                  e.dataTransfer.setData(DRAG_TYPE, item.key);
                  e.dataTransfer.setData("text/plain", item.key);
                  e.dataTransfer.effectAllowed = "copy";
                }}
              >
                <span className="library-drawer-thumb">
                  <DrawerThumb
                    item={item}
                    failed={failedThumbs.has(item.id)}
                    onFail={() => {
                      setFailedThumbs((prev) => new Set(prev).add(item.id));
                    }}
                  />
                </span>
                {item.type === "video" && <span className="library-drawer-type">Video</span>}
                <span className="library-drawer-name" title={item.name}>
                  {item.name}
                </span>
              </button>
            );
          })
        )}
      </div>

      <div className="library-drawer-foot">
        {selectedIds.length > 0 && (
          <button
            type="button"
            onClick={() => {
              setSelectedIds([]);
            }}
          >
            Clear
          </button>
        )}
        <button
          type="button"
          className="primary fill-btn"
          disabled={selectedIds.length === 0 || filling}
          onClick={() => {
            void handleFill();
          }}
        >
          {mode === "video"
            ? selectedIds.length > 0
              ? `Add to timeline (${String(selectedIds.length)})`
              : "Add to timeline"
            : selectedIds.length > 0
              ? `Fill slide (${String(selectedIds.length)})`
              : "Fill slide"}
        </button>
      </div>
    </aside>
  );
}
