import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { requestThumbs } from "./media";
import type { PagedList } from "./pagedList";
import { indicesInRect, isSelected, type Selection } from "./selection";
import { Tile } from "./Tile";
import type { ItemHandlers } from "./itemEvents";
import type { MediaItem } from "./types";
import { useVirtualRows } from "./virtual";

const LABEL_HEIGHT = 30;

export interface GridLayout {
  columns: number;
  tileWidth: number;
  rowHeight: number;
}

export interface RubberBand {
  keys: string[];
  additive: boolean;
  done: boolean;
}

interface Props extends ItemHandlers {
  list: PagedList;
  version: number;
  tileSize: number;
  selection: Selection;
  focusIndex: number | null;
  hoverPreviews: boolean;
  onLayout: (layout: GridLayout) => void;
  onBackground: () => void;
  onBackgroundMenu: (event: React.MouseEvent) => void;
  onRubberBand: (band: RubberBand) => void;
}

interface Band {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  additive: boolean;
}

export function Grid(props: Props) {
  const { list, version, tileSize, selection, focusIndex, hoverPreviews } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [band, setBand] = useState<Band | null>(null);
  const bandRef = useRef<Band | null>(null);
  const updateBand = (next: Band | null) => {
    bandRef.current = next;
    setBand(next);
  };

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      setWidth(el.clientWidth);
    });
    observer.observe(el);
    setWidth(el.clientWidth);
    return () => {
      observer.disconnect();
    };
  }, []);

  const columns = Math.max(1, Math.floor(width / tileSize));
  const tileWidth = width > 0 ? width / columns : tileSize;
  const frame = Math.round(tileWidth - 12);
  const rowHeight = Math.round(frame + LABEL_HEIGHT);
  const total = list.total;
  const rows = Math.ceil(total / columns);

  const virtual = useVirtualRows(scroller, rows, rowHeight, 4);
  const { scrollToIndex } = virtual;

  const { onLayout } = props;
  useEffect(() => {
    onLayout({ columns, tileWidth, rowHeight });
  }, [columns, tileWidth, rowHeight, onLayout]);

  const virtualRows = virtual.items;
  const firstRow = virtualRows[0]?.index ?? 0;
  const lastRow = virtualRows[virtualRows.length - 1]?.index ?? 0;
  const visibleRows = Math.max(1, lastRow - firstRow);

  useEffect(() => {
    if (total === 0) return;
    list.ensure(firstRow * columns, (lastRow + visibleRows + 1) * columns);
    const visible: MediaItem[] = [];
    for (let i = firstRow * columns; i < Math.min(total, (lastRow + visibleRows + 1) * columns); i++) {
      const item = list.item(i);
      if (item?.kind === "media") visible.push(item);
    }
    requestThumbs(visible);
  }, [list, version, firstRow, lastRow, visibleRows, columns, total]);

  useEffect(() => {
    if (focusIndex !== null) scrollToIndex(Math.floor(focusIndex / columns));
  }, [focusIndex, columns, scrollToIndex]);

  const toContent = (e: React.PointerEvent) => {
    const el = scroller.current;
    if (!el) return { x: 0, y: 0 };
    const box = el.getBoundingClientRect();
    return { x: e.clientX - box.left + el.scrollLeft, y: e.clientY - box.top + el.scrollTop };
  };

  const bandKeys = (b: Band): string[] => {
    const rect = {
      left: Math.min(b.x0, b.x1),
      right: Math.max(b.x0, b.x1),
      top: Math.min(b.y0, b.y1),
      bottom: Math.max(b.y0, b.y1),
    };
    const keys: string[] = [];
    for (const index of indicesInRect(rect, { columns, tileWidth, rowHeight, total })) {
      const item = list.item(index);
      if (item) keys.push(item.key);
    }
    return keys;
  };

  return (
    <div
      ref={scroller}
      className="scroller"
      role="grid"
      aria-label="Files"
      aria-rowcount={rows}
      onContextMenu={(e) => {
        if (e.target !== e.currentTarget && !(e.target instanceof Element && e.target === e.currentTarget.firstElementChild)) {
          return;
        }
        props.onBackgroundMenu(e);
      }}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        const p = toContent(e);
        e.currentTarget.setPointerCapture(e.pointerId);
        updateBand({ x0: p.x, y0: p.y, x1: p.x, y1: p.y, additive: e.metaKey || e.ctrlKey });
        if (!(e.metaKey || e.ctrlKey)) props.onBackground();
      }}
      onPointerMove={(e) => {
        const current = bandRef.current;
        if (!current) return;
        const p = toContent(e);
        const next = { ...current, x1: p.x, y1: p.y };
        updateBand(next);
        props.onRubberBand({ keys: bandKeys(next), additive: next.additive, done: false });
      }}
      onPointerUp={() => {
        const done = bandRef.current;
        if (done && (Math.abs(done.x1 - done.x0) > 3 || Math.abs(done.y1 - done.y0) > 3)) {
          props.onRubberBand({ keys: bandKeys(done), additive: done.additive, done: true });
        }
        updateBand(null);
      }}
    >
      <div style={{ height: virtual.totalSize, position: "relative" }}>
        {virtualRows.map((row) => {
          const tiles = [];
          for (let col = 0; col < columns; col++) {
            const index = row.index * columns + col;
            if (index >= total) break;
            const item = list.item(index);
            tiles.push(
              <Tile
                key={item?.key ?? `slot-${String(index)}`}
                item={item}
                index={index}
                left={col * tileWidth}
                top={row.start}
                width={tileWidth}
                height={rowHeight}
                frame={frame}
                selected={item ? isSelected(selection, item.key) : false}
                focused={focusIndex === index}
                hoverPreviews={hoverPreviews}
                dragType={props.dragType}
                onItemClick={props.onItemClick}
                onItemMenu={props.onItemMenu}
                onOpen={props.onOpen}
                onDragItem={props.onDragItem}
                onDropOnFolder={props.onDropOnFolder}
                onDropFiles={props.onDropFiles}
              />,
            );
          }
          return tiles;
        })}
        {band && (
          <div
            className="rubber"
            style={{
              left: Math.min(band.x0, band.x1),
              top: Math.min(band.y0, band.y1),
              width: Math.abs(band.x1 - band.x0),
              height: Math.abs(band.y1 - band.y0),
            }}
          />
        )}
      </div>
    </div>
  );
}
