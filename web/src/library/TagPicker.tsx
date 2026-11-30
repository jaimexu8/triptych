import { useEffect, useRef, useState } from "react";
import { send } from "../api";
import type { Tag, TagGroup } from "./types";

interface Props {
  tags: Tag[];
  tagGroups: TagGroup[];
  activeTagIds: Set<number>;
  someTagIds?: Set<number>; // For bulk selection: tags that some items have
  onToggleTag: (tagId: number) => void;
  onTagCreated: (tag: Tag) => void;
  onClose?: () => void;
}

export function TagPicker({
  tags,
  tagGroups,
  activeTagIds,
  someTagIds = new Set(),
  onToggleTag,
  onTagCreated,
  onClose,
}: Props) {
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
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
  const filteredTags = tags.filter((t) => t.path.toLowerCase().includes(needle));
  const exactMatch = tags.some((t) => t.name.toLowerCase() === needle || t.path.toLowerCase() === needle);

  const handleCreate = async () => {
    const name = query.trim();
    if (!name || exactMatch || creating) return;
    setCreating(true);
    try {
      const created = await send<Tag>("POST", "/api/tags", { name });
      onTagCreated(created);
      onToggleTag(created.id);
      setQuery("");
    } finally {
      setCreating(false);
    }
  };

  // Group tags by group_id
  const ungrouped = filteredTags.filter((t) => t.group_id === null);
  const grouped = tagGroups
    .map((g) => ({
      group: g,
      tags: filteredTags.filter((t) => t.group_id === g.id),
    }))
    .filter((g) => g.tags.length > 0);

  return (
    <div className="tag-picker-popover" ref={containerRef}>
      <input
        type="text"
        placeholder="Search or add tag…"
        value={query}
        autoFocus
        onChange={(e) => { setQuery(e.target.value); }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !exactMatch && query.trim()) {
            e.preventDefault();
            void handleCreate();
          } else if (e.key === "Escape" && onClose) {
            onClose();
          }
        }}
      />

      <div className="tag-list-scroll">
        {grouped.map(({ group, tags: grpTags }) => (
          <div key={group.id}>
            <div className="tag-picker-group">
              {group.name} {group.exclusive ? "(exclusive)" : ""}
            </div>
            {grpTags.map((t) => {
              const all = activeTagIds.has(t.id);
              const some = !all && someTagIds.has(t.id);
              return (
                <button
                  key={t.id}
                  type="button"
                  className={`tag-picker-item ${all ? "selected" : ""}`}
                  onClick={() => { onToggleTag(t.id); }}
                >
                  <span style={{ display: "flex", alignContent: "center", alignItems: "center", gap: 6 }}>
                    {t.color && <span className="dot" style={{ background: t.color }} />}
                    <span>{t.name}</span>
                  </span>
                  <span>{all ? "✓" : some ? "–" : ""}</span>
                </button>
              );
            })}
          </div>
        ))}

        {ungrouped.length > 0 && (
          <div>
            {grouped.length > 0 && <div className="tag-picker-group">Tags</div>}
            {ungrouped.map((t) => {
              const all = activeTagIds.has(t.id);
              const some = !all && someTagIds.has(t.id);
              return (
                <button
                  key={t.id}
                  type="button"
                  className={`tag-picker-item ${all ? "selected" : ""}`}
                  onClick={() => { onToggleTag(t.id); }}
                >
                  <span style={{ display: "flex", alignContent: "center", alignItems: "center", gap: 6 }}>
                    {t.color && <span className="dot" style={{ background: t.color }} />}
                    <span>{t.name}</span>
                  </span>
                  <span>{all ? "✓" : some ? "–" : ""}</span>
                </button>
              );
            })}
          </div>
        )}

        {filteredTags.length === 0 && !query.trim() && (
          <p className="muted" style={{ padding: 12, margin: 0, textAlign: "center", fontSize: 12 }}>
            No tags yet. Type to create one.
          </p>
        )}
      </div>

      {query.trim() && !exactMatch && (
        <button
          type="button"
          className="primary"
          onClick={() => void handleCreate()}
          disabled={creating}
          style={{ width: "100%", fontSize: 12 }}
        >
          + Create tag "{query.trim()}"
        </button>
      )}
    </div>
  );
}
