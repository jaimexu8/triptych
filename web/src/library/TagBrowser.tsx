import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Modal } from "./Modal";
import { tagChildren } from "./tagTree";
import type { Tag } from "./types";

const STORAGE_KEY = "triptych.tag-browser.expanded";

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
  onClose,
}: {
  tags: Tag[];
  activeTagName: string | null;
  onSelect: (tag: Tag) => void;
  onClose: () => void;
}) {
  const [expanded, setExpanded] = useState(loadExpanded);

  const update = (change: (next: Set<number>) => void) => {
    setExpanded((current) => {
      const next = new Set(current);
      change(next);
      saveExpanded(next);
      return next;
    });
  };

  const branch = (parentId: number | null, depth: number) =>
    tagChildren(tags, parentId).map((tag) => {
      const children = tagChildren(tags, tag.id);
      const open = expanded.has(tag.id);
      return (
        <li key={tag.id}>
          <div className="tag-browser-row" style={{ paddingLeft: depth * 16 }}>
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
      {tags.length === 0 ? <p className="muted">No tags yet.</p> : <ul className="tag-browser">{branch(null, 0)}</ul>}
    </Modal>
  );
}
