import { useEffect, useMemo, useRef } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { requestThumbs, thumbUrl } from "./media";
import { isFocusableMedia } from "./mediaSequence";
import type { PagedList } from "./pagedList";
import type { MediaItem } from "./types";

const WINDOW = 60;

interface Props {
  list: PagedList;
  index: number;
  mediaIndices?: number[];
  collapsed: boolean;
  onSelect: (index: number) => void;
  onCollapse: (collapsed: boolean) => void;
}

export function Filmstrip({ list, index, mediaIndices: mediaIdxs, collapsed, onSelect, onCollapse }: Props) {
  const strip = useRef<HTMLDivElement>(null);
  const idxs = useMemo(() => {
    if (mediaIdxs && mediaIdxs.length > 0) return mediaIdxs;
    const built: number[] = [];
    for (let i = 0; i < list.total; i++) {
      if (isFocusableMedia(list.item(i))) built.push(i);
    }
    return built;
  }, [list, mediaIdxs]);
  const pos = idxs.indexOf(index);
  const startPos = Math.max(0, (pos === -1 ? 0 : pos) - WINDOW);
  const endPos = Math.min(idxs.length - 1, (pos === -1 ? 0 : pos) + WINDOW);
  const windowIdxs = idxs.slice(startPos, endPos + 1);

  useEffect(() => {
    const first = windowIdxs[0];
    const last = windowIdxs[windowIdxs.length - 1];
    if (!collapsed && first !== undefined && last !== undefined) {
      list.ensure(first, last);
    }
  }, [list, windowIdxs, collapsed]);

  useEffect(() => {
    if (collapsed) return;
    const media: MediaItem[] = [];
    for (const i of windowIdxs) {
      const item = list.item(i);
      if (item?.kind === "media") media.push(item);
    }
    requestThumbs(media);
  });

  useEffect(() => {
    strip.current
      ?.querySelector<HTMLElement>("[aria-current='true']")
      ?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [index, collapsed]);

  const cells: React.ReactNode[] = [];
  if (!collapsed) {
    for (const i of windowIdxs) {
      const item = list.item(i);
      const media = item?.kind === "media" ? item : null;
      const current = i === index;
      cells.push(
        <button
          key={item?.key ?? `pending-${String(i)}`}
          type="button"
          className={media ? "filmstrip-cell" : "filmstrip-cell skeleton"}
          aria-current={current}
          aria-label={media?.name ?? "Loading"}
          title={media?.name}
          disabled={!media}
          onClick={() => {
            onSelect(i);
          }}
        >
          {media?.has_thumb ? (
            <img src={thumbUrl(media)} alt="" draggable={false} loading="lazy" />
          ) : (
            <span className="placeholder">{media?.ext ?? ""}</span>
          )}
        </button>,
      );
    }
  }

  return (
    <div className={collapsed ? "filmstrip collapsed" : "filmstrip"}>
      <button
        type="button"
        className={collapsed ? "ghost filmstrip-toggle" : "ghost icon-btn filmstrip-toggle"}
        aria-expanded={!collapsed}
        aria-label={collapsed ? "Expand thumbnails" : "Collapse thumbnails"}
        title={collapsed ? "Expand thumbnails" : "Collapse thumbnails"}
        onClick={() => {
          onCollapse(!collapsed);
        }}
      >
        {collapsed ? (
          <>
            <ChevronUp size={14} strokeWidth={1.5} aria-hidden="true" />
            <span>Thumbnails</span>
          </>
        ) : (
          <ChevronDown size={14} strokeWidth={1.5} aria-hidden="true" />
        )}
      </button>
      {!collapsed && (
        <div ref={strip} className="filmstrip-track" role="group" aria-label="Thumbnails">
          {cells}
        </div>
      )}
    </div>
  );
}
