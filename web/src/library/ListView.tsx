import { useEffect, useRef, useState } from "react";
import { Check, File, Folder } from "lucide-react";
import { formatBytes, formatDate, formatDuration } from "./format";
import { ImportantMark } from "./ImportantMark";
import { requestThumbs, thumbUrl } from "./media";
import type { PagedList } from "./pagedList";
import { type ItemHandlers, useItemEvents } from "./itemEvents";
import { isSelected, type Selection } from "./selection";
import type { Item, ListColumns, MediaItem } from "./types";
import { useVirtualRows } from "./virtual";

const ROW = 40;

interface Column {
  id: string;
  label: string;
  width: number;
  numeric?: boolean;
  render: (item: Item) => React.ReactNode;
}

function media(item: Item): MediaItem | null {
  return item.kind === "media" ? item : null;
}

const COLUMNS: Column[] = [
  {
    id: "name",
    label: "Name",
    width: 320,
    render: (item) => (
      <>
        {item.kind === "media" && item.has_thumb ? (
          <img src={thumbUrl(item)} alt="" />
        ) : (
          <span className="mini" aria-hidden="true">
            {item.kind === "folder" ? <Folder size={14} strokeWidth={1.5} /> : <File size={14} strokeWidth={1.5} />}
          </span>
        )}
        {item.important && <ImportantMark />}
        <span>{item.name}</span>
      </>
    ),
  },
  {
    id: "type",
    label: "Type",
    width: 100,
    render: (item) => (item.kind === "folder" ? "Folder" : `${item.type} · ${item.ext}`),
  },
  {
    id: "size",
    label: "Size",
    width: 96,
    numeric: true,
    render: (item) => (media(item) ? formatBytes(media(item)?.size_bytes ?? 0) : ""),
  },
  {
    id: "dimensions",
    label: "Dimensions",
    width: 120,
    numeric: true,
    render: (item) => {
      const m = media(item);
      return m?.width && m.height ? `${String(m.width)} × ${String(m.height)}` : "";
    },
  },
  {
    id: "duration",
    label: "Duration",
    width: 88,
    numeric: true,
    render: (item) => formatDuration(media(item)?.duration_ms ?? null),
  },
  { id: "modified", label: "Modified", width: 176, render: (item) => formatDate(media(item)?.mtime ?? null) },
  {
    id: "tags",
    label: "Tags",
    width: 72,
    numeric: true,
    render: (item) => (item.tag_count ? String(item.tag_count) : ""),
  },
];

interface Props extends ItemHandlers {
  list: PagedList;
  version: number;
  selection: Selection;
  focusIndex: number | null;
  columns: ListColumns;
  onColumns: (columns: ListColumns) => void;
  onBackground: () => void;
  onBackgroundMenu: (event: React.MouseEvent) => void;
}

function ListRow({
  item,
  index,
  top,
  selected,
  focused,
  cols,
  handlers,
}: {
  item: Item | undefined;
  index: number;
  top: number;
  selected: boolean;
  focused: boolean;
  cols: Column[];
  handlers: ItemHandlers;
}) {
  const { over, events } = useItemEvents(index, item, handlers);
  const classes = ["list-row", selected ? "selected" : "", focused ? "focused" : "", over ? "drop-over" : ""];
  return (
    <div className={classes.join(" ")} style={{ top, height: ROW }} role="row" aria-selected={selected} {...events}>
      {cols.map((c) => (
        <div key={c.id} className={`col ${c.id}${c.numeric ? " num" : ""}`} style={{ width: c.width, flex: "none" }}>
          {item ? c.render(item) : <span className="skeleton skeleton-line" style={{ width: "70%" }} />}
        </div>
      ))}
    </div>
  );
}

export function orderedColumns(config: ListColumns): Column[] {
  const order = config.order ?? COLUMNS.map((c) => c.id);
  const hidden = new Set(config.hidden ?? []);
  const known = [...order, ...COLUMNS.map((c) => c.id).filter((id) => !order.includes(id))];
  return known
    .map((id) => COLUMNS.find((c) => c.id === id))
    .filter((c): c is Column => c !== undefined && (c.id === "name" || !hidden.has(c.id)))
    .map((c) => ({ ...c, width: config.widths?.[c.id] ?? c.width }));
}

export function ListView(props: Props) {
  const { list, version, selection, focusIndex, columns: config } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const cols = orderedColumns(config);
  const totalWidth = cols.reduce((sum, c) => sum + c.width, 0);

  const virtual = useVirtualRows(scroller, list.total, ROW, 10);
  const { scrollToIndex } = virtual;
  const rows = virtual.items;
  const first = rows[0]?.index ?? 0;
  const last = rows[rows.length - 1]?.index ?? 0;

  useEffect(() => {
    if (list.total === 0) return;
    list.ensure(first, last + (last - first) + 1);
    const visible: MediaItem[] = [];
    for (let i = first; i <= last; i++) {
      const item = list.item(i);
      if (item?.kind === "media") visible.push(item);
    }
    requestThumbs(visible);
  }, [list, version, first, last]);

  useEffect(() => {
    if (focusIndex !== null) scrollToIndex(focusIndex);
  }, [focusIndex, scrollToIndex]);

  const resize = (id: string, startX: number, startWidth: number) => {
    const move = (e: PointerEvent) => {
      const width = Math.max(50, startWidth + e.clientX - startX);
      props.onColumns({ ...config, widths: { ...config.widths, [id]: width } });
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const reorder = (source: string, target: string) => {
    const ids = cols.map((c) => c.id);
    const from = ids.indexOf(source);
    const to = ids.indexOf(target);
    if (from < 0 || to < 0 || from === to) return;
    ids.splice(to, 0, ...ids.splice(from, 1));
    props.onColumns({ ...config, order: ids });
  };

  const hidden = new Set(config.hidden ?? []);

  return (
    <div
      ref={scroller}
      className="scroller"
      role="grid"
      aria-label="Files"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) props.onBackground();
        setMenu(null);
      }}
      onContextMenu={(e) => {
        if (e.target !== e.currentTarget) return;
        props.onBackgroundMenu(e);
      }}
    >
      <div
        className="list-header"
        style={{ width: Math.max(totalWidth, 0), minWidth: "100%" }}
        onContextMenu={(e) => {
          e.preventDefault();
          setMenu({ x: e.clientX, y: e.clientY });
        }}
      >
        {cols.map((c) => (
          <div
            key={c.id}
            className={c.numeric ? "col num" : "col"}
            style={{ width: c.width, flex: "none" }}
            role="columnheader"
            draggable
            onDragStart={() => {
              setDragging(c.id);
            }}
            onDragOver={(e) => {
              e.preventDefault();
            }}
            onDrop={() => {
              if (dragging) reorder(dragging, c.id);
              setDragging(null);
            }}
          >
            {c.label}
            <span
              className="resize"
              onPointerDown={(e) => {
                e.stopPropagation();
                e.preventDefault();
                resize(c.id, e.clientX, c.width);
              }}
            />
          </div>
        ))}
      </div>
      {menu && (
        <div className="menu-panel" style={{ position: "fixed", left: menu.x, top: menu.y, right: "auto" }} role="menu">
          {COLUMNS.filter((c) => c.id !== "name").map((c) => (
            <button
              key={c.id}
              role="menuitemcheckbox"
              aria-checked={!hidden.has(c.id)}
              onClick={() => {
                const next = new Set(hidden);
                if (next.has(c.id)) next.delete(c.id);
                else next.add(c.id);
                props.onColumns({ ...config, hidden: [...next] });
              }}
            >
              <Check
                size={14}
                strokeWidth={1.5}
                className="icon-sm"
                style={{ visibility: hidden.has(c.id) ? "hidden" : "visible" }}
                aria-hidden="true"
              />
              <span>{c.label}</span>
            </button>
          ))}
        </div>
      )}
      <div style={{ height: virtual.totalSize + 30, position: "relative", minWidth: totalWidth }}>
        {rows.map((row) => {
          const item = list.item(row.index);
          return (
            <ListRow
              key={item?.key ?? `slot-${String(row.index)}`}
              item={item}
              index={row.index}
              top={row.start}
              selected={item ? isSelected(selection, item.key) : false}
              focused={focusIndex === row.index}
              cols={cols}
              handlers={props}
            />
          );
        })}
      </div>
    </div>
  );
}
