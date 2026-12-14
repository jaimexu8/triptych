import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, Minus } from "lucide-react";
import { send } from "../api";
import { matchTagQuery, tagChildren, tagDisplayPath } from "./tagTree";
import type { Tag } from "./types";

interface Props {
  tags: Tag[];
  activeTagIds: Set<number>;
  someTagIds?: Set<number>;
  onToggleTag: (tagId: number) => void;
  onTagCreated: (tag: Tag) => void;
  onClose?: () => void;
}

export function TagPicker({
  tags,
  activeTagIds,
  someTagIds = new Set(),
  onToggleTag,
  onTagCreated,
  onClose,
}: Props) {
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const [parentId, setParentId] = useState<number | null>(null);
  const [collapsed, setCollapsed] = useState<Set<number>>(() => new Set());
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (onClose && containerRef.current && !containerRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    document.addEventListener("mousedown", handler);
    return () => {
      document.removeEventListener("mousedown", handler);
    };
  }, [onClose]);

  const needle = query.trim().toLowerCase();
  const searching = needle.length > 0;
  const filteredTags = useMemo(() => matchTagQuery(tags, needle), [tags, needle]);
  const filteredIds = useMemo(() => new Set(filteredTags.map((t) => t.id)), [filteredTags]);
  const exactMatch = tags.some((t) => t.name.toLowerCase() === needle || t.path.toLowerCase() === needle);

  const handleCreate = async () => {
    const name = query.trim();
    if (!name || exactMatch || creating) return;
    setCreating(true);
    try {
      const created = await send<Tag>("POST", "/api/tags", { name, parent_id: parentId });
      onTagCreated(created);
      onToggleTag(created.id);
      setQuery("");
    } catch (err: unknown) {
      // surface via create button label by leaving query; browser console not needed
      window.alert(err instanceof Error ? err.message : "Could not create tag");
    } finally {
      setCreating(false);
    }
  };

  const toggleCollapse = (id: number) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderTree = (parent: number | null, depth: number): React.ReactNode => {
    const nodes = tagChildren(tags, parent).filter((t) => {
      if (!searching) return true;
      if (filteredIds.has(t.id)) return true;
      // keep ancestors of matches
      return tags.some((m) => filteredIds.has(m.id) && (m.path === t.path || m.path.startsWith(`${t.path}/`)));
    });
    return nodes.map((t) => {
      const kids = tagChildren(tags, t.id);
      const hasKids = kids.length > 0;
      const open = searching || !collapsed.has(t.id);
      const all = activeTagIds.has(t.id);
      const some = !all && someTagIds.has(t.id);
      const match = !searching || filteredIds.has(t.id);
      return (
        <div key={t.id} className="tag-picker-node" style={{ marginLeft: depth * 12 }}>
          <div className="tag-picker-row">
            {hasKids ? (
              <button
                type="button"
                className="tag-picker-twist"
                aria-expanded={open}
                onClick={() => {
                  toggleCollapse(t.id);
                }}
              >
                {open ? <ChevronDown size={14} strokeWidth={1.5} aria-hidden="true" /> : <ChevronRight size={14} strokeWidth={1.5} aria-hidden="true" />}
              </button>
            ) : (
              <span className="tag-picker-twist spacer" />
            )}
            <button
              type="button"
              className={`tag-picker-item ${all ? "selected" : ""} ${match ? "" : "dim"}`}
              onClick={() => {
                onToggleTag(t.id);
              }}
              title={tagDisplayPath(t)}
            >
              <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                {t.color && <span className="dot" style={{ background: t.color }} />}
                <span>{t.name}</span>
                {t.exclusive && <span className="muted">excl.</span>}
              </span>
              {all ? (
                <Check size={14} strokeWidth={1.75} aria-hidden="true" />
              ) : some ? (
                <Minus size={14} strokeWidth={1.75} aria-hidden="true" />
              ) : null}
            </button>
          </div>
          {hasKids && open && renderTree(t.id, depth + 1)}
        </div>
      );
    });
  };

  return (
    <div className="tag-picker-popover" ref={containerRef}>
      <input
        type="text"
        placeholder="Search or add tag"
        value={query}
        autoFocus
        onChange={(e) => {
          setQuery(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !exactMatch && query.trim()) {
            e.preventDefault();
            void handleCreate();
          } else if (e.key === "Escape" && onClose) {
            onClose();
          }
        }}
      />

      <div className="tag-list-scroll">{renderTree(null, 0)}</div>

      {filteredTags.length === 0 && !query.trim() && (
        <p className="muted" style={{ padding: 12, margin: 0, textAlign: "center", fontSize: 12 }}>
          No tags yet. Type to create one.
        </p>
      )}

      {query.trim() && !exactMatch && (
        <div className="tag-picker-create">
          <select
            aria-label="Parent tag"
            value={parentId ?? ""}
            onChange={(e) => {
              setParentId(e.target.value === "" ? null : Number(e.target.value));
            }}
          >
            <option value="">Top level</option>
            {tags.map((t) => (
              <option key={t.id} value={t.id}>
                {tagDisplayPath(t)}
              </option>
            ))}
          </select>
          <button type="button" className="primary" onClick={() => void handleCreate()} disabled={creating}>
            Create "{query.trim()}"
          </button>
        </div>
      )}
    </div>
  );
}
