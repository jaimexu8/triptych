import { useState } from "react";
import { ChevronDown, ChevronRight, GripVertical } from "lucide-react";
import { Modal } from "./Modal";
import { canReparentTag, TAG_DRAG_TYPE, tagChildren } from "./tagTree";
import type { Tag } from "./types";

const STORAGE_KEY = "triptych.tag-browser.expanded";

function readDraggedTagId(dt: DataTransfer, fallback: number | null): number | null {
  const raw = dt.getData(TAG_DRAG_TYPE);
  if (raw) {
    const parsed = Number(raw);
    if (Number.isInteger(parsed) && parsed > 0) return parsed;
  }
  return fallback;
}

export function loadExpanded(storage: Pick<Storage, "getItem"> = sessionStorage): Set<number> {
  try {
    const raw: unknown = JSON.parse(storage.getItem(STORAGE_KEY) ?? "[]");
    return new Set(Array.isArray(raw) ? raw.filter((v): v is number => typeof v === "number") : []);
  } catch {
    return new Set();
  }
}

export function saveExpanded(expanded: Set<number>, storage: Pick<Storage, "setItem"> = sessionStorage): void {
  storage.setItem(STORAGE_KEY, JSON.stringify([...expanded]));
}

export function TagBrowser({
  tags,
  activeTagName,
  onSelect,
  onMoveTag,
  onClose,
}: {
  tags: Tag[];
  activeTagName: string | null;
  onSelect: (tag: Tag) => void;
  onMoveTag?: (tagId: number, parentId: number | null) => Promise<void>;
  onClose: () => void;
}) {
  const [expanded, setExpanded] = useState(loadExpanded);
  const [draggingId, setDraggingId] = useState<number | null>(null);
  const [dropTarget, setDropTarget] = useState<number | "root" | null>(null);

  const canDrag = onMoveTag !== undefined;
  const draggingTag = draggingId === null ? null : (tags.find((t) => t.id === draggingId) ?? null);

  const update = (change: (next: Set<number>) => void) => {
    setExpanded((current) => {
      const next = new Set(current);
      change(next);
      saveExpanded(next);
      return next;
    });
  };

  const dropOn = (sourceId: number, parentId: number | null) => {
    if (!onMoveTag || !canReparentTag(tags, sourceId, parentId)) return;
    if (parentId !== null) {
      update((next) => {
        next.add(parentId);
      });
    }
    void onMoveTag(sourceId, parentId);
  };

  const branch = (parentId: number | null, depth: number) =>
    tagChildren(tags, parentId).map((tag) => {
      const children = tagChildren(tags, tag.id);
      const open = expanded.has(tag.id);
      const isDragging = draggingId === tag.id;
      const isDropOver = dropTarget === tag.id;
      return (
        <li key={tag.id}>
          <div
            className={`tag-browser-row${isDragging ? " tag-row-dragging" : ""}${isDropOver ? " drop-over" : ""}`}
            style={{ paddingLeft: depth * 16 }}
            data-tag-id={tag.id}
            draggable={canDrag}
            onDragStart={(e) => {
              if (!canDrag) return;
              e.stopPropagation();
              e.dataTransfer.setData(TAG_DRAG_TYPE, String(tag.id));
              e.dataTransfer.setData("text/plain", String(tag.id));
              e.dataTransfer.effectAllowed = "move";
              setDraggingId(tag.id);
              setDropTarget(null);
            }}
            onDragOver={(e) => {
              if (!canDrag || draggingId === null || !canReparentTag(tags, draggingId, tag.id)) return;
              e.preventDefault();
              e.stopPropagation();
              e.dataTransfer.dropEffect = "move";
              if (dropTarget !== tag.id) setDropTarget(tag.id);
            }}
            onDragLeave={(e) => {
              if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
              if (dropTarget === tag.id) setDropTarget(null);
            }}
            onDrop={(e) => {
              if (!canDrag) return;
              e.preventDefault();
              e.stopPropagation();
              const sourceId = readDraggedTagId(e.dataTransfer, draggingId);
              setDraggingId(null);
              setDropTarget(null);
              if (sourceId !== null) dropOn(sourceId, tag.id);
            }}
            onDragEnd={() => {
              setDraggingId(null);
              setDropTarget(null);
            }}
          >
            {canDrag && (
              <span className="tag-drag-handle" aria-hidden="true" title="Drag onto another tag to nest">
                <GripVertical size={14} strokeWidth={1.5} />
              </span>
            )}
            {children.length > 0 ? (
              <button
                type="button"
                className="tag-browser-toggle"
                aria-label={open ? `Collapse ${tag.name}` : `Expand ${tag.name}`}
                aria-expanded={open}
                onClick={() => {
                  update((next) => {
                    if (open) next.delete(tag.id);
                    else next.add(tag.id);
                  });
                }}
              >
                {open ? <ChevronDown size={14} strokeWidth={1.5} aria-hidden="true" /> : <ChevronRight size={14} strokeWidth={1.5} aria-hidden="true" />}
              </button>
            ) : (
              <span className="tag-browser-toggle" />
            )}
            <button
              type="button"
              className="tag-browser-tag"
              draggable={canDrag}
              title={tag.path}
              aria-current={activeTagName === tag.name ? "true" : undefined}
              onClick={() => {
                if (children.length > 0) {
                  update((next) => {
                    next.add(tag.id);
                  });
                }
                onSelect(tag);
              }}
            >
              {tag.color && <span className="dot" style={{ background: tag.color }} />}
              <span>{tag.name}</span>
              <span className="muted">{tag.total_count ?? tag.media_count}</span>
            </button>
          </div>
          {open && children.length > 0 && <ul>{branch(tag.id, depth + 1)}</ul>}
        </li>
      );
    });

  return (
    <Modal title="Tags" onClose={onClose}>
      {tags.length === 0 ? (
        <p className="muted">No tags yet.</p>
      ) : (
        <>
          {canDrag && <p className="tag-browser-hint">Drag a tag onto another to nest it.</p>}
          <ul className="tag-browser">{branch(null, 0)}</ul>
          {canDrag && draggingTag?.parent_id != null && (
            <div
              className={`tag-drop-root${dropTarget === "root" ? " drop-over" : ""}`}
              onDragOver={(e) => {
                if (!canReparentTag(tags, draggingTag.id, null)) return;
                e.preventDefault();
                e.dataTransfer.dropEffect = "move";
                if (dropTarget !== "root") setDropTarget("root");
              }}
              onDragLeave={(e) => {
                if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
                if (dropTarget === "root") setDropTarget(null);
              }}
              onDrop={(e) => {
                e.preventDefault();
                const sourceId = readDraggedTagId(e.dataTransfer, draggingId);
                setDraggingId(null);
                setDropTarget(null);
                if (sourceId !== null) dropOn(sourceId, null);
              }}
            >
              Drop here to move to top level
            </div>
          )}
        </>
      )}
    </Modal>
  );
}
