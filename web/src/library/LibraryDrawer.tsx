import { useEffect, useId, useState } from "react";
import { getJson } from "../api";
import { DRAG_TYPE } from "./drag";
import { requestThumbs } from "./media";
import { TagQueryInput } from "./TagQueryInput";
import type { BrowsePage, MediaItem } from "./types";
import { LoadingInline } from "./Loading";

interface Props {
  mode: "video" | "slides";
  onAdd: (mediaIds: number[]) => Promise<boolean>;
  onPreviewMedia: (mediaId: number) => void;
}

type TypeFilter = "all" | "image" | "video";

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

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      const parts: string[] = [];
      if (typeFilter === "image") parts.push("type:image");
      else if (typeFilter === "video") parts.push("type:video");
      if (search.trim()) parts.push(search.trim());

      void getJson<BrowsePage>("/api/browse", {
        view: "all",
        flat: true,
        sort: "name",
        desc: false,
        seed: 0,
        offset: 0,
        limit: 200,
        search: parts.length > 0 ? parts.join(" ") : null,
      })
        .then((page) => {
          if (cancelled) return;
          const media = page.items.filter(
            (i): i is MediaItem => i.kind === "media" && (i.type === "image" || i.type === "video") && i.status !== "missing",
          );
          requestThumbs(media);
          setItems(media);
          setLoading(false);
        })
        .catch(() => {
          if (!cancelled) setLoading(false);
        });
    }, 150);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [search, typeFilter]);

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
                  {item.has_thumb && !failedThumbs.has(item.id) ? (
                    <img
                      src={`/api/media/${String(item.id)}/thumb`}
                      alt=""
                      loading="lazy"
                      onError={() => {
                        setFailedThumbs((prev) => new Set(prev).add(item.id));
                      }}
                    />
                  ) : (
                    <span className="library-drawer-placeholder">{item.ext || item.type}</span>
                  )}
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
