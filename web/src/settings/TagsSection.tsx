import { useCallback, useEffect, useState } from "react";
import { GripVertical, Star } from "lucide-react";
import { getJson, send } from "../api";
import { ConfirmModal } from "../library/FileModals";
import { canReparentTag, TAG_DRAG_TYPE, tagChildren, tagDescendants, tagDisplayPath } from "../library/tagTree";
import type { Tag } from "../library/types";

const SLOTS = [1, 2, 3, 4, 5, 6, 7, 8, 9];
const HEX_COLOR = /^#[0-9a-fA-F]{6}$/;

function normalizeHexColor(value: string | null | undefined): string {
  return value && HEX_COLOR.test(value) ? value : "#df3c85";
}

function readDraggedTagId(dt: DataTransfer, fallback: number | null): number | null {
  const raw = dt.getData(TAG_DRAG_TYPE);
  if (raw) {
    const parsed = Number(raw);
    if (Number.isInteger(parsed) && parsed > 0) return parsed;
  }
  return fallback;
}

interface Confirm {
  title: string;
  message: string;
  confirmLabel: string;
  onConfirm: () => void;
  extra?: { label: string; onClick: () => void };
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "That didn't work.";
}

function ParentSelect({
  tags,
  value,
  onChange,
  exclude,
  none,
}: {
  tags: Tag[];
  value: number | null;
  onChange: (id: number | null) => void;
  exclude?: Set<number>;
  none: string;
}) {
  return (
    <select
      value={value ?? ""}
      onChange={(e) => {
        onChange(e.target.value === "" ? null : Number(e.target.value));
      }}
    >
      <option value="">{none}</option>
      {tags
        .filter((t) => !exclude?.has(t.id))
        .map((t) => (
          <option key={t.id} value={t.id}>
            {tagDisplayPath(t)}
          </option>
        ))}
    </select>
  );
}

export function TagsSection({ onChanged }: { onChanged: () => void }) {
  const [tags, setTags] = useState<Tag[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [draggingId, setDraggingId] = useState<number | null>(null);
  const [dropTarget, setDropTarget] = useState<number | "root" | null>(null);

  const load = useCallback(async () => {
    const r = await getJson<{ tags: Tag[] }>("/api/tags");
    setTags(r.tags);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void getJson<{ tags: Tag[] }>("/api/tags").then((r) => {
      if (!cancelled) setTags(r.tags);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const change = async (run: () => Promise<unknown>, done: string): Promise<{ ok: boolean; error?: string }> => {
    try {
      await run();
      await load();
      onChanged();
      setMessage({ text: done });
      return { ok: true };
    } catch (err: unknown) {
      const text = errorText(err);
      setMessage({ text, error: true });
      return { ok: false, error: text };
    }
  };

  const moveTag = async (tagId: number, parentId: number | null) => {
    if (!canReparentTag(tags, tagId, parentId)) return;
    const dragged = tags.find((t) => t.id === tagId);
    const parent = parentId === null ? null : (tags.find((t) => t.id === parentId) ?? null);
    const label = parent ? `Moved ${dragged?.name ?? "tag"} under ${parent.name}` : `Moved ${dragged?.name ?? "tag"} to top level`;
    await change(() => send("PATCH", `/api/tags/${String(tagId)}`, { parent_id: parentId ?? 0 }), label);
  };

  const selected = selectedId === null ? null : (tags.find((t) => t.id === selectedId) ?? null);
  const draggingTag = draggingId === null ? null : (tags.find((t) => t.id === draggingId) ?? null);

  const deleteTag = (t: Tag) => {
    const childCount = tagChildren(tags, t.id).length;
    const count = t.total_count ?? t.media_count;
    if (childCount === 0) {
      setConfirm({
        title: `Delete tag "${t.name}"?`,
        message:
          count > 0
            ? `${String(count)} file${count === 1 ? " uses" : "s use"} this tag. They keep everything else.`
            : "No files use this tag.",
        confirmLabel: "Delete tag",
        onConfirm: () => {
          void change(() => send("DELETE", `/api/tags/${String(t.id)}`), `Deleted tag ${t.name}`);
          setEditing(null);
          if (selectedId === t.id) setSelectedId(null);
        },
      });
      return;
    }
    setConfirm({
      title: `Delete tag "${t.name}"?`,
      message: `It has ${String(childCount)} child tag${childCount === 1 ? "" : "s"}. Delete them too, or move them up to the parent?`,
      confirmLabel: "Delete with children",
      onConfirm: () => {
        void change(
          () => send("DELETE", `/api/tags/${String(t.id)}?mode=delete_children`),
          `Deleted tag ${t.name} and children`,
        );
        setEditing(null);
        if (selectedId === t.id) setSelectedId(null);
      },
      extra: {
        label: "Move children up",
        onClick: () => {
          void change(
            () => send("DELETE", `/api/tags/${String(t.id)}?mode=reparent_children`),
            `Deleted tag ${t.name}`,
          );
          setEditing(null);
          if (selectedId === t.id) setSelectedId(null);
        },
      },
    });
  };

  const renderNode = (t: Tag, depth: number): React.ReactNode => {
    const kids = tagChildren(tags, t.id);
    const count = t.total_count ?? t.media_count;
    const direct = t.direct_count ?? t.media_count;
    const isDragging = draggingId === t.id;
    const isDropOver = dropTarget === t.id;
    return (
      <div key={t.id} className="tag-group" style={{ marginLeft: depth === 0 ? 0 : 16 }}>
        {editing === t.id ? (
          <TagEditor
            key={t.id}
            tag={t}
            tags={tags}
            onCancel={() => {
              setEditing(null);
            }}
            onSave={async (changes, slot) => {
              const nextName = typeof changes.name === "string" && changes.name.trim() ? changes.name.trim() : t.name;
              const result = await change(async () => {
                await send("PATCH", `/api/tags/${String(t.id)}`, changes);
                if (slot !== t.pinned_slot) {
                  await send("POST", "/api/tags/pinned", { tag_id: t.id, slot });
                }
              }, `Saved tag ${nextName}`);
              if (result.ok) setEditing(null);
              return result;
            }}
            onMerge={(targetId) => {
              const target = tags.find((x) => x.id === targetId);
              setConfirm({
                title: `Merge "${t.name}" into "${target?.name ?? ""}"?`,
                message: `Files tagged ${t.name} get ${target?.name ?? "the other tag"}, and ${t.name} is deleted.`,
                confirmLabel: "Merge",
                onConfirm: () => {
                  void change(
                    () => send("POST", `/api/tags/${String(t.id)}/merge`, { target_tag_id: targetId }),
                    `Merged ${t.name} into ${target?.name ?? ""}`,
                  );
                  setEditing(null);
                  if (selectedId === t.id) setSelectedId(null);
                },
              });
            }}
            onDelete={() => {
              deleteTag(t);
            }}
          />
        ) : (
          <div
            className={`tag-group-head${selectedId === t.id ? " selected" : ""}${isDragging ? " tag-row-dragging" : ""}${isDropOver ? " drop-over" : ""}`}
            data-tag-id={t.id}
            draggable
            onDragStart={(e) => {
              e.stopPropagation();
              e.dataTransfer.setData(TAG_DRAG_TYPE, String(t.id));
              e.dataTransfer.setData("text/plain", String(t.id));
              e.dataTransfer.effectAllowed = "move";
              setDraggingId(t.id);
              setDropTarget(null);
            }}
            onDragOver={(e) => {
              if (draggingId === null || !canReparentTag(tags, draggingId, t.id)) return;
              e.preventDefault();
              e.stopPropagation();
              e.dataTransfer.dropEffect = "move";
              if (dropTarget !== t.id) setDropTarget(t.id);
            }}
            onDragLeave={(e) => {
              if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
              if (dropTarget === t.id) setDropTarget(null);
            }}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              const sourceId = readDraggedTagId(e.dataTransfer, draggingId);
              setDraggingId(null);
              setDropTarget(null);
              if (sourceId !== null) void moveTag(sourceId, t.id);
            }}
            onDragEnd={() => {
              setDraggingId(null);
              setDropTarget(null);
            }}
          >
            <span className="tag-drag-handle" aria-hidden="true" title="Drag onto another tag to nest">
              <GripVertical size={14} strokeWidth={1.5} />
            </span>
            <button
              type="button"
              className="ghost"
              draggable
              aria-pressed={selectedId === t.id}
              onClick={() => {
                setSelectedId((cur) => (cur === t.id ? null : t.id));
              }}
              onDoubleClick={() => {
                setEditing(t.id);
              }}
            >
              {t.color && <span className="dot" style={{ background: t.color }} />}
              <strong>{t.name}</strong>
            </button>
            {t.exclusive && <span className="chip">one child per file</span>}
            {t.implies_important && (
              <span className="chip">
                <Star size={11} strokeWidth={1.75} fill="currentColor" style={{ color: "var(--hl)" }} aria-hidden="true" />
                <span>implies Favorite</span>
              </span>
            )}
            {t.pinned_slot && <kbd>{t.pinned_slot}</kbd>}
            <span className="muted" title={`${String(direct)} direct · ${String(count)} total`}>
              {count}
            </span>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                setEditing(t.id);
              }}
            >
              Edit
            </button>
          </div>
        )}
        {kids.map((c) => renderNode(c, depth + 1))}
      </div>
    );
  };

  const roots = tagChildren(tags, null);

  return (
    <section aria-labelledby="tags">
      <h2 id="tags">Tags</h2>
      <p className="muted">
        Tags nest under other tags. Names are unique across the vault. Drag tags onto each other to nest them, click to select a
        parent for new tags, or double-click / Edit to change one.
      </p>
      {message && (
        <p role={message.error ? "alert" : "status"} style={{ color: message.error ? "var(--danger)" : "var(--hl)" }}>
          {message.text}
        </p>
      )}
      <div className="tag-tree">
        {roots.map((t) => renderNode(t, 0))}
        {tags.length === 0 && <p className="muted">No tags yet.</p>}
      </div>
      {draggingTag?.parent_id != null && (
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
            if (sourceId !== null) void moveTag(sourceId, null);
          }}
        >
          Drop here to move to top level
        </div>
      )}
      <NewTagForm
        key={selected?.id ?? "root"}
        tags={tags}
        defaultParentId={selected?.id ?? null}
        parentHint={selected ? `Under ${selected.name}` : "Top level"}
        onCreate={async (body) => (await change(() => send("POST", "/api/tags", body), `Created tag ${body.name}`)).ok}
      />
      {confirm && (
        <ConfirmModal
          {...confirm}
          danger
          onClose={() => {
            setConfirm(null);
          }}
        />
      )}
    </section>
  );
}

function TagEditor({
  tag,
  tags,
  onSave,
  onCancel,
  onMerge,
  onDelete,
}: {
  tag: Tag;
  tags: Tag[];
  onSave: (changes: Record<string, unknown>, slot: number | null) => Promise<{ ok: boolean; error?: string }>;
  onCancel: () => void;
  onMerge: (targetId: number) => void;
  onDelete: () => void;
}) {
  const [name, setName] = useState(tag.name);
  const [parentId, setParentId] = useState(tag.parent_id);
  const [color, setColor] = useState(tag.custom_color ? normalizeHexColor(tag.custom_color) : "");
  const [slot, setSlot] = useState(tag.pinned_slot);
  const [exclusive, setExclusive] = useState(Boolean(tag.exclusive));
  const [implies, setImplies] = useState(tag.implies_important);
  const [mergeTarget, setMergeTarget] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    const trimmed = name.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    setError(null);
    try {
      const result = await onSave(
        {
          name: trimmed,
          parent_id: parentId ?? 0,
          color,
          exclusive,
          implies_important: implies,
        },
        slot,
      );
      if (!result.ok) setError(result.error ?? "Couldn't save tag.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form
      className="tag-editor"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <input
        aria-label="Tag name"
        value={name}
        autoFocus
        onChange={(e) => {
          setName(e.target.value);
          if (error) setError(null);
        }}
      />
      <ParentSelect
        tags={tags}
        value={parentId}
        onChange={setParentId}
        exclude={tagDescendants(tags, tag.id)}
        none="Top level"
      />
      <label className="inline">
        <input
          type="checkbox"
          checked={color !== ""}
          onChange={(e) => {
            setColor(e.target.checked ? normalizeHexColor(tag.color) : "");
          }}
        />
        Own color
      </label>
      {color !== "" && (
        <input
          type="color"
          aria-label="Tag color"
          value={normalizeHexColor(color)}
          onChange={(e) => {
            setColor(e.target.value);
          }}
        />
      )}
      <select
        aria-label="Pinned slot"
        value={slot ?? ""}
        onChange={(e) => {
          setSlot(e.target.value === "" ? null : Number(e.target.value));
        }}
      >
        <option value="">Not pinned</option>
        {SLOTS.map((n) => (
          <option key={n} value={n}>
            Pinned {n}
          </option>
        ))}
      </select>
      <label className="inline">
        <input
          type="checkbox"
          checked={exclusive}
          onChange={(e) => {
            setExclusive(e.target.checked);
          }}
        />
        One child tag per file
      </label>
      <label className="inline">
        <input
          type="checkbox"
          checked={implies}
          onChange={(e) => {
            setImplies(e.target.checked);
          }}
        />
        <Star size={12} strokeWidth={1.75} fill="currentColor" style={{ color: "var(--hl)" }} aria-hidden="true" />
        Implies Favorite
      </label>
      {error && (
        <p className="tag-editor-error" role="alert">
          {error}
        </p>
      )}
      <div className="tag-editor-actions">
        <button type="submit" className="primary" disabled={!name.trim() || saving}>
          {saving ? "Saving…" : "Save"}
        </button>
        <button type="button" disabled={saving} onClick={onCancel}>
          Cancel
        </button>
        <select
          aria-label="Merge into"
          value={mergeTarget ?? ""}
          onChange={(e) => {
            setMergeTarget(e.target.value === "" ? null : Number(e.target.value));
          }}
        >
          <option value="">Merge into…</option>
          {tags
            .filter((t) => t.id !== tag.id)
            .map((t) => (
              <option key={t.id} value={t.id}>
                {tagDisplayPath(t)}
              </option>
            ))}
        </select>
        <button
          type="button"
          disabled={mergeTarget === null || saving}
          onClick={() => {
            if (mergeTarget !== null) onMerge(mergeTarget);
          }}
        >
          Merge
        </button>
        <button type="button" className="danger" disabled={saving} onClick={onDelete}>
          Delete
        </button>
      </div>
    </form>
  );
}

function NewTagForm({
  tags,
  defaultParentId,
  parentHint,
  onCreate,
}: {
  tags: Tag[];
  defaultParentId: number | null;
  parentHint: string;
  onCreate: (body: {
    name: string;
    parent_id: number | null;
    exclusive: boolean;
    implies_important: boolean;
  }) => Promise<boolean>;
}) {
  const [name, setName] = useState("");
  const [parentId, setParentId] = useState<number | null>(defaultParentId);
  const [exclusive, setExclusive] = useState(false);
  const [implies, setImplies] = useState(false);

  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        const submitted = name;
        void onCreate({
          name: submitted.trim(),
          parent_id: parentId,
          exclusive,
          implies_important: implies,
        }).then((ok) => {
          if (ok) setName((current) => (current === submitted ? "" : current));
        });
      }}
    >
      <input
        placeholder={`New tag (${parentHint})`}
        aria-label="New tag name"
        value={name}
        onChange={(e) => {
          setName(e.target.value);
        }}
      />
      <ParentSelect tags={tags} value={parentId} onChange={setParentId} none="Top level" />
      <label className="inline">
        <input
          type="checkbox"
          checked={exclusive}
          onChange={(e) => {
            setExclusive(e.target.checked);
          }}
        />
        One child per file
      </label>
      <label className="inline">
        <input
          type="checkbox"
          checked={implies}
          onChange={(e) => {
            setImplies(e.target.checked);
          }}
        />
        <Star size={12} strokeWidth={1.75} fill="currentColor" style={{ color: "var(--hl)" }} aria-hidden="true" />
        Implies Favorite
      </label>
      <button type="submit" className="primary" disabled={!name.trim()}>
        Add tag
      </button>
    </form>
  );
}
