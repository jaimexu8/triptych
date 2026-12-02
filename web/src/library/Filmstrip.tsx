import { useEffect, useRef } from "react";
import { requestThumbs, thumbUrl } from "./media";
import type { PagedList } from "./pagedList";
import type { MediaItem } from "./types";

const WINDOW = 60;

interface Props {
  list: PagedList;
  index: number;
  collapsed: boolean;
  onSelect: (index: number) => void;
  onCollapse: (collapsed: boolean) => void;
}

export function Filmstrip({ list, index, collapsed, onSelect, onCollapse }: Props) {
  const strip = useRef<HTMLDivElement>(null);
  const start = Math.max(0, index - WINDOW);
  const end = Math.min(list.total - 1, index + WINDOW);

  useEffect(() => {
    if (!collapsed) list.ensure(start, end);
  }, [list, start, end, collapsed]);

  useEffect(() => {
    if (collapsed) return;
    const media: MediaItem[] = [];
    for (let i = start; i <= end; i++) {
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
    for (let i = start; i <= end; i++) {
      const item = list.item(i);
      const current = i === index;
      cells.push(
        <button
          key={item?.key ?? `pending-${String(i)}`}
          type="button"
          className={item ? "filmstrip-cell" : "filmstrip-cell skeleton"}
          aria-current={current}
          aria-label={item?.name ?? "Loading"}
          title={item?.name}
          disabled={!item}
          onClick={() => {
            onSelect(i);
          }}
        >
          {item?.kind === "folder" ? (
            <span className="folder-glyph" />
          ) : item?.has_thumb ? (
            <img src={thumbUrl(item)} alt="" draggable={false} loading="lazy" />
          ) : (
            <span className="placeholder">{item?.ext ?? ""}</span>
          )}
        </button>,
      );
    }
  }

  return (
    <div className={collapsed ? "filmstrip collapsed" : "filmstrip"}>
      <button
        type="button"
        className="ghost filmstrip-toggle"
        aria-expanded={!collapsed}
        aria-label={collapsed ? "Expand thumbnails" : "Collapse thumbnails"}
        title={collapsed ? "Expand thumbnails" : "Collapse thumbnails"}
        onClick={() => {
          onCollapse(!collapsed);
        }}
      >
        {collapsed ? "▴ Thumbnails" : "▾"}
      </button>
      {!collapsed && (
        <div ref={strip} className="filmstrip-track" role="group" aria-label="Thumbnails">
          {cells}
        </div>
      )}
    </div>
  );
}
