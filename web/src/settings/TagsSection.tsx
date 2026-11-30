import { useCallback, useEffect, useState } from "react";
import { getJson, send } from "../api";
import { ConfirmModal } from "../library/FileModals";
import type { Tag, TagGroup } from "../library/types";

const SLOTS = [1, 2, 3, 4, 5, 6, 7, 8, 9];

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

function groupPath(groups: TagGroup[], id: number | null): string {
  const names: string[] = [];
  let current = groups.find((g) => g.id === id);
  while (current) {
    names.unshift(current.name);
    const parent = current.parent_id;
    current = groups.find((g) => g.id === parent);
  }
  return names.join(" › ");
}

function descendants(groups: TagGroup[], id: number): Set<number> {
  const found = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const g of groups) {
      if (g.parent_id !== null && found.has(g.parent_id) && !found.has(g.id)) {
        found.add(g.id);
        grew = true;
      }
    }
  }
  return found;
}

export function TagsSection({ onChanged }: { onChanged: () => void }) {
  const [tags, setTags] = useState<Tag[]>([]);
  const [groups, setGroups] = useState<TagGroup[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [editingGroup, setEditingGroup] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);

  const load = useCallback(() => {
    void getJson<{ tags: Tag[] }>("/api/tags").then((r) => {
      setTags(r.tags);
    });
    void getJson<{ groups: TagGroup[] }>("/api/tag-groups").then((r) => {
      setGroups(r.groups);
    });
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const change = async (request: Promise<unknown>, done: string) => {
    try {
      await request;
      setMessage(done);
      load();
      onChanged();
      return true;
    } catch (err: unknown) {
      setMessage(errorText(err));
      return false;
    }
  };

  const deleteTag = (t: Tag) => {
    setConfirm({
      title: `Delete tag "${t.name}"?`,
      message:
        t.media_count > 0
          ? `${String(t.media_count)} file${t.media_count === 1 ? " uses" : "s use"} this tag. They keep everything else.`
          : "No files use this tag.",
      confirmLabel: "Delete tag",
      onConfirm: () => {
        void change(send("DELETE", `/api/tags/${String(t.id)}`), `Deleted tag ${t.name}`);
        setEditing(null);
      },
    });
  };

  const deleteGroup = (g: TagGroup) => {
    const moveUp = () => void change(send("DELETE", `/api/tag-groups/${String(g.id)}`), `Deleted group ${g.name}`);
    if (g.tag_count === 0) {
      setConfirm({ title: `Delete group "${g.name}"?`, message: "It has no tags.", confirmLabel: "Delete group", onConfirm: moveUp });
      return;
    }
    setConfirm({
      title: `Delete group "${g.name}"?`,
      message: `It holds ${String(g.tag_count)} tag${g.tag_count === 1 ? "" : "s"}. Delete them too, or move them up to the parent group?`,
      confirmLabel: "Delete group and tags",
      onConfirm: () =>
        void change(send("DELETE", `/api/tag-groups/${String(g.id)}?delete_tags=true`), `Deleted group ${g.name} and its tags`),
      extra: { label: "Move tags up", onClick: moveUp },
    });
  };

  const renderGroup = (g: TagGroup | null, depth: number): React.ReactNode => {
    const id = g?.id ?? null;
    const own = tags.filter((t) => t.group_id === id);
    const children = groups.filter((c) => c.parent_id === id);
    if (!g && own.length === 0) return children.map((c) => renderGroup(c, depth));
    return (
      <div key={id ?? "root"} className="tag-group" style={{ marginLeft: depth * 16 }}>
        {g ? (
          editingGroup === g.id ? (
            <GroupEditor
              group={g}
              groups={groups}
              onCancel={() => {
                setEditingGroup(null);
              }}
              onSave={async (changes) => {
                if (await change(send("PATCH", `/api/tag-groups/${String(g.id)}`, changes), `Saved group ${g.name}`)) {
                  setEditingGroup(null);
                }
              }}
              onDelete={() => {
                deleteGroup(g);
              }}
            />
          ) : (
            <div className="tag-group-head">
              <button
                type="button"
                className="ghost"
                onClick={() => {
                  setEditingGroup(g.id);
                }}
              >
                {g.color && <span className="dot" style={{ background: g.color }} />}
                <strong>{g.name}</strong>
              </button>
              {g.exclusive && <span className="chip">one per file</span>}
              {g.implies_important && <span className="chip">★ implies Important</span>}
            </div>
          )
        ) : (
          <div className="tag-group-head muted">Ungrouped</div>
        )}
        <div className="tag-chips">
          {own.map((t) =>
            editing === t.id ? (
              <TagEditor
                key={t.id}
                tag={t}
                tags={tags}
                groups={groups}
                onCancel={() => {
                  setEditing(null);
                }}
                onSave={async (changes, slot) => {
                  const requests: Promise<unknown>[] = [send("PATCH", `/api/tags/${String(t.id)}`, changes)];
                  if (slot !== t.pinned_slot) requests.push(send("POST", "/api/tags/pinned", { tag_id: t.id, slot }));
                  if (await change(Promise.all(requests), `Saved tag ${t.name}`)) setEditing(null);
                }}
                onMerge={(targetId) => {
                  const target = tags.find((x) => x.id === targetId);
                  setConfirm({
                    title: `Merge "${t.name}" into "${target?.name ?? ""}"?`,
                    message: `Files tagged ${t.name} get ${target?.name ?? "the other tag"}, and ${t.name} is deleted.`,
                    confirmLabel: "Merge",
                    onConfirm: () => {
                      void change(
                        send("POST", `/api/tags/${String(t.id)}/merge`, { target_tag_id: targetId }),
                        `Merged ${t.name} into ${target?.name ?? ""}`,
                      );
                      setEditing(null);
                    },
                  });
                }}
                onDelete={() => {
                  deleteTag(t);
                }}
              />
            ) : (
              <button
                key={t.id}
                type="button"
                className="tag-badge"
                title={`${t.path} · ${String(t.media_count)} file${t.media_count === 1 ? "" : "s"}. Click to edit.`}
                onClick={() => {
                  setEditing(t.id);
                }}
              >
                {t.color && <span className="dot" style={{ background: t.color }} />}
                <span>{t.name}</span>
                {t.pinned_slot && <kbd>{t.pinned_slot}</kbd>}
                {t.implies_important && <span title="Implies Important">★</span>}
                <span className="muted">{t.media_count}</span>
              </button>
            ),
          )}
          {g && own.length === 0 && <span className="muted">No tags</span>}
        </div>
        {children.map((c) => renderGroup(c, depth + 1))}
      </div>
    );
  };

  return (
    <section aria-labelledby="tags">
      <h2 id="tags">Tags</h2>
      <p className="muted">
        Click a tag or group to edit it. Tags are written by path, like People/Family/Alice, so names only need to be unique in
        their group.
      </p>
      {message && (
        <p role="status" style={{ color: "var(--hl)" }}>
          {message}
        </p>
      )}
      <div className="tag-tree">
        {renderGroup(null, 0)}
        {tags.length === 0 && groups.length === 0 && <p className="muted">No tags yet.</p>}
      </div>
      <NewGroupForm
        groups={groups}
        onCreate={(body) => change(send("POST", "/api/tag-groups", body), `Created group ${body.name}`)}
      />
      <NewTagForm groups={groups} onCreate={(body) => change(send("POST", "/api/tags", body), `Created tag ${body.name}`)} />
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

function GroupSelect({
  groups,
  value,
  onChange,
  exclude,
  none,
}: {
  groups: TagGroup[];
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
      {groups
        .filter((g) => !exclude?.has(g.id))
        .map((g) => (
          <option key={g.id} value={g.id}>
            {groupPath(groups, g.id)}
          </option>
        ))}
    </select>
  );
}

function TagEditor({
  tag,
  tags,
  groups,
  onSave,
  onCancel,
  onMerge,
  onDelete,
}: {
  tag: Tag;
  tags: Tag[];
  groups: TagGroup[];
  onSave: (changes: Record<string, unknown>, slot: number | null) => Promise<void>;
  onCancel: () => void;
  onMerge: (targetId: number) => void;
  onDelete: () => void;
}) {
  const [name, setName] = useState(tag.name);
  const [groupId, setGroupId] = useState(tag.group_id);
  const [color, setColor] = useState(tag.custom_color ?? "");
  const [slot, setSlot] = useState(tag.pinned_slot);
  const [implies, setImplies] = useState(tag.implies_important);
  const [mergeTarget, setMergeTarget] = useState<number | null>(null);
  return (
    <form
      className="tag-editor"
      onSubmit={(e) => {
        e.preventDefault();
        void onSave({ name, group_id: groupId ?? 0, color, implies_important: implies }, slot);
      }}
    >
      <input
        aria-label="Tag name"
        value={name}
        autoFocus
        onChange={(e) => {
          setName(e.target.value);
        }}
      />
      <GroupSelect groups={groups} value={groupId} onChange={setGroupId} none="No group" />
      <label className="inline">
        <input
          type="checkbox"
          checked={color !== ""}
          onChange={(e) => {
            setColor(e.target.checked ? (tag.color ?? "#df3c85") : "");
          }}
        />
        Own color
      </label>
      {color !== "" && (
        <input
          type="color"
          aria-label="Tag color"
          value={color}
          onChange={(e) => {
            setColor(e.target.value);
          }}
        />
      )}
      <select
        aria-label="Favorite slot"
        value={slot ?? ""}
        onChange={(e) => {
          setSlot(e.target.value === "" ? null : Number(e.target.value));
        }}
      >
        <option value="">Not a favorite</option>
        {SLOTS.map((n) => (
          <option key={n} value={n}>
            Favorite {n}
          </option>
        ))}
      </select>
      <label className="inline">
        <input
          type="checkbox"
          checked={implies}
          onChange={(e) => {
            setImplies(e.target.checked);
          }}
        />
        ★ Implies Important
      </label>
      <div className="tag-editor-actions">
        <button type="submit" className="primary" disabled={!name.trim()}>
          Save
        </button>
        <button type="button" onClick={onCancel}>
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
                {t.path}
              </option>
            ))}
        </select>
        <button
          type="button"
          disabled={mergeTarget === null}
          onClick={() => {
            if (mergeTarget !== null) onMerge(mergeTarget);
          }}
        >
          Merge
        </button>
        <button type="button" className="danger" onClick={onDelete}>
          Delete
        </button>
      </div>
    </form>
  );
}

function GroupEditor({
  group,
  groups,
  onSave,
  onCancel,
  onDelete,
}: {
  group: TagGroup;
  groups: TagGroup[];
  onSave: (changes: Record<string, unknown>) => Promise<void>;
  onCancel: () => void;
  onDelete: () => void;
}) {
  const [name, setName] = useState(group.name);
  const [parentId, setParentId] = useState(group.parent_id);
  const [color, setColor] = useState(group.color ?? "");
  const [exclusive, setExclusive] = useState(group.exclusive);
  const [implies, setImplies] = useState(group.implies_important);
  return (
    <form
      className="tag-editor"
      onSubmit={(e) => {
        e.preventDefault();
        void onSave({ name, parent_id: parentId ?? 0, color, exclusive, implies_important: implies });
      }}
    >
      <input
        aria-label="Group name"
        value={name}
        autoFocus
        onChange={(e) => {
          setName(e.target.value);
        }}
      />
      <GroupSelect
        groups={groups}
        value={parentId}
        onChange={setParentId}
        exclude={descendants(groups, group.id)}
        none="Top level"
      />
      <label className="inline">
        <input
          type="checkbox"
          checked={color !== ""}
          onChange={(e) => {
            setColor(e.target.checked ? "#4f8cff" : "");
          }}
        />
        Color
      </label>
      {color !== "" && (
        <input
          type="color"
          aria-label="Group color"
          value={color}
          onChange={(e) => {
            setColor(e.target.value);
          }}
        />
      )}
      <label className="inline">
        <input
          type="checkbox"
          checked={exclusive}
          onChange={(e) => {
            setExclusive(e.target.checked);
          }}
        />
        One tag per file
      </label>
      <label className="inline">
        <input
          type="checkbox"
          checked={implies}
          onChange={(e) => {
            setImplies(e.target.checked);
          }}
        />
        ★ Implies Important
      </label>
      <div className="tag-editor-actions">
        <button type="submit" className="primary" disabled={!name.trim()}>
          Save
        </button>
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className="danger" onClick={onDelete}>
          Delete group
        </button>
      </div>
    </form>
  );
}

function NewGroupForm({
  groups,
  onCreate,
}: {
  groups: TagGroup[];
  onCreate: (body: { name: string; parent_id: number | null; exclusive: boolean }) => Promise<boolean>;
}) {
  const [name, setName] = useState("");
  const [parentId, setParentId] = useState<number | null>(null);
  const [exclusive, setExclusive] = useState(false);
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        const submitted = name;
        void onCreate({ name: submitted.trim(), parent_id: parentId, exclusive }).then((ok) => {
          if (ok) setName((current) => (current === submitted ? "" : current));
        });
      }}
    >
      <input
        placeholder="New group (e.g. Rating, Status)"
        aria-label="New group name"
        value={name}
        onChange={(e) => {
          setName(e.target.value);
        }}
      />
      <GroupSelect groups={groups} value={parentId} onChange={setParentId} none="Top level" />
      <label className="inline">
        <input
          type="checkbox"
          checked={exclusive}
          onChange={(e) => {
            setExclusive(e.target.checked);
          }}
        />
        One tag per file
      </label>
      <button type="submit" disabled={!name.trim()}>
        Add group
      </button>
    </form>
  );
}

function NewTagForm({
  groups,
  onCreate,
}: {
  groups: TagGroup[];
  onCreate: (body: { name: string; group_id: number | null; implies_important: boolean }) => Promise<boolean>;
}) {
  const [name, setName] = useState("");
  const [groupId, setGroupId] = useState<number | null>(null);
  const [implies, setImplies] = useState(false);
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        const submitted = name;
        void onCreate({ name: submitted.trim(), group_id: groupId, implies_important: implies }).then((ok) => {
          if (ok) setName((current) => (current === submitted ? "" : current));
        });
      }}
    >
      <input
        placeholder="New tag"
        aria-label="New tag name"
        value={name}
        onChange={(e) => {
          setName(e.target.value);
        }}
      />
      <GroupSelect groups={groups} value={groupId} onChange={setGroupId} none="No group" />
      <label className="inline">
        <input
          type="checkbox"
          checked={implies}
          onChange={(e) => {
            setImplies(e.target.checked);
          }}
        />
        ★ Implies Important
      </label>
      <button type="submit" className="primary" disabled={!name.trim()}>
        Add tag
      </button>
    </form>
  );
}
