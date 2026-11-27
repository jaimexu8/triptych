import { useEffect, useRef, useState } from "react";
import { ApiError, getJson, send } from "../api";
import { formatCount, formatDate } from "../library/format";
import type { Settings, Source, Tag, TagGroup } from "../library/types";

interface Props {
  settings: Settings;
  anchor: string | null;
  onChange: (changes: Partial<Settings>) => void;
  onLock: () => void;
  onQuit: () => void;
}

interface SourceList {
  sources: Source[];
  mount_roots: string[];
}

async function errorDetail(error: unknown): Promise<string> {
  if (error instanceof ApiError) {
    try {
      const body = (await error.response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") return body.detail;
    } catch {
      return "That didn't work.";
    }
  }
  return "That didn't work.";
}

interface IndexError {
  id: number;
  path: string;
  error: string;
}

function Toggle({ label, hint, value, onChange }: { label: string; hint?: string; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="setting-row">
      <span className="label">
        {label}
        {hint && <small>{hint}</small>}
      </span>
      <input
        type="checkbox"
        checked={value}
        onChange={(e) => {
          onChange(e.target.checked);
        }}
      />
    </label>
  );
}

function NumberRow(props: {
  label: string;
  hint?: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (v: number) => void;
}) {
  const [draft, setDraft] = useState(String(props.value));
  const commit = () => {
    const parsed = Number(draft);
    if (Number.isFinite(parsed) && parsed >= props.min && parsed <= props.max) props.onChange(parsed);
    else setDraft(String(props.value));
  };
  return (
    <label className="setting-row">
      <span className="label">
        {props.label}
        {props.hint && <small>{props.hint}</small>}
      </span>
      <input
        type="number"
        min={props.min}
        max={props.max}
        step={props.step ?? 1}
        value={draft}
        style={{ width: 90 }}
        onChange={(e) => {
          setDraft(e.target.value);
        }}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
        }}
      />
    </label>
  );
}

export function SettingsPage({ settings, anchor, onChange, onLock, onQuit }: Props) {
  const [sources, setSources] = useState<Source[]>([]);
  const [errors, setErrors] = useState<IndexError[]>([]);
  const [newPath, setNewPath] = useState("");
  const [addPass, setAddPass] = useState("");
  const [mountRoots, setMountRoots] = useState<string[]>([]);
  const [sourceMessage, setSourceMessage] = useState<string | null>(null);
  const [oldPass, setOldPass] = useState("");
  const [newPass, setNewPass] = useState("");
  const [passMessage, setPassMessage] = useState<string | null>(null);
  const errorsRef = useRef<HTMLElement>(null);

  // Tag management
  const [tags, setTags] = useState<Tag[]>([]);
  const [tagGroups, setTagGroups] = useState<TagGroup[]>([]);
  const [newGroupName, setNewGroupName] = useState("");
  const [newGroupExclusive, setNewGroupExclusive] = useState(false);
  const [newTagName, setNewTagName] = useState("");
  const [newTagGroupId, setNewTagGroupId] = useState<number | "">("");
  const [newTagColor, setNewTagColor] = useState("#df3c85");
  const [newTagPinned, setNewTagPinned] = useState<number | "">("");
  const [newTagImplies, setNewTagImplies] = useState(false);
  const [mergeSource, setMergeSource] = useState<number | "">("");
  const [mergeTarget, setMergeTarget] = useState<number | "">("");
  const [tagMessage, setTagMessage] = useState<string | null>(null);

  const loadTags = () => {
    Promise.all([
      getJson<{ tags: Tag[] }>("/api/tags"),
      getJson<{ groups: TagGroup[] }>("/api/tag-groups"),
    ])
      .then(([t, g]) => {
        setTags(t.tags);
        setTagGroups(g.groups);
      })
      .catch(() => undefined);
  };

  useEffect(() => {
    loadTags();
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([getJson<SourceList>("/api/sources"), getJson<{ errors: IndexError[] }>("/api/errors")])
      .then(([s, e]) => {
        if (cancelled) return;
        setSources(s.sources);
        setMountRoots(s.mount_roots);
        setErrors(e.errors);
        if (anchor === "errors") errorsRef.current?.scrollIntoView();
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [anchor]);

  const sourceChange = async (request: Promise<unknown>, done: string) => {
    try {
      await request;
      const list = await getJson<SourceList>("/api/sources");
      setSources(list.sources);
      setSourceMessage(done);
      setNewPath("");
      setAddPass("");
    } catch (e) {
      setAddPass("");
      setSourceMessage(await errorDetail(e));
    }
  };

  return (
    <div className="settings">
      <h1>Settings</h1>

      <section aria-labelledby="security">
        <h2 id="security">Security</h2>
        <div className="setting-row">
          <span className="label">
            Encrypted vault
            <small>Catalog, folder tag databases and thumbnails are encrypted with your passphrase.</small>
          </span>
          <span className="muted">On</span>
        </div>
        <NumberRow
          label="Auto-lock after inactivity"
          hint="Minutes without keyboard or mouse input in any Triptych tab."
          value={settings.auto_lock_minutes}
          min={1}
          max={240}
          onChange={(v) => {
            onChange({ auto_lock_minutes: v });
          }}
        />
        <form
          className="setting-row"
          onSubmit={(e) => {
            e.preventDefault();
            setPassMessage(null);
            send("POST", "/api/passphrase", { old: oldPass, new: newPass })
              .then(() => {
                setPassMessage("Passphrase changed.");
                setOldPass("");
                setNewPass("");
              })
              .catch((err: unknown) => {
                setPassMessage(
                  err instanceof ApiError && err.status === 403 ? "The current passphrase is wrong." : "Use at least 8 characters.",
                );
              });
          }}
        >
          <span className="label">
            Change passphrase
            {passMessage && <small>{passMessage}</small>}
          </span>
          <span style={{ display: "flex", gap: 6 }}>
            <input
              type="password"
              placeholder="Current"
              aria-label="Current passphrase"
              autoComplete="current-password"
              value={oldPass}
              onChange={(e) => {
                setOldPass(e.target.value);
              }}
            />
            <input
              type="password"
              placeholder="New"
              aria-label="New passphrase"
              autoComplete="new-password"
              value={newPass}
              onChange={(e) => {
                setNewPass(e.target.value);
              }}
            />
            <button type="submit" disabled={!oldPass || newPass.length < 8}>
              Change
            </button>
          </span>
        </form>
        <div className="setting-row">
          <span className="label">Lock or quit</span>
          <span style={{ display: "flex", gap: 6 }}>
            <button onClick={onLock}>Lock now</button>
            <button onClick={onQuit}>Quit Triptych</button>
          </span>
        </div>
      </section>

      <section aria-labelledby="sources">
        <h2 id="sources">Local folders</h2>
        {sources.length === 0 && <p className="muted">No local folders yet.</p>}
        {sources.map((s) => (
          <div key={s.id} className="source">
            <span>
              <code>{s.path}</code>
              {s.read_only && <span className="chip">read-only, tags kept in ~/Triptych</span>}
              {s.state === "unavailable" && <span className="chip danger">unavailable</span>}
            </span>
            <button
              className="danger"
              onClick={() => {
                void sourceChange(send("DELETE", `/api/sources/${String(s.id)}`), `Removed ${s.path}.`);
              }}
            >
              Remove
            </button>
            <small>
              {formatCount(s.files)} files
              {s.pending > 0 ? `, ${formatCount(s.pending)} waiting to be indexed` : ""}
              {s.errors > 0 ? `, ${formatCount(s.errors)} unreadable` : ""}
              {s.last_scan_at ? ` · scanned ${formatDate(s.last_scan_at)}` : ""}
            </small>
          </div>
        ))}
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void sourceChange(
              send("POST", "/api/sources", { path: newPath.trim(), passphrase: addPass }),
              `Added ${newPath.trim()}; indexing starts now.`,
            );
          }}
        >
          <input
            type="text"
            placeholder="/Users/you/Pictures"
            aria-label="Folder path"
            value={newPath}
            onChange={(e) => {
              setNewPath(e.target.value);
            }}
          />
          <input
            type="password"
            placeholder="Passphrase"
            aria-label="Passphrase"
            autoComplete="current-password"
            style={{ flex: "0 0 160px" }}
            value={addPass}
            onChange={(e) => {
              setAddPass(e.target.value);
            }}
          />
          <button type="submit" disabled={!newPath.trim() || !addPass}>
            Add folder
          </button>
        </form>
        <p className="muted" style={{ fontSize: 12 }}>
          {mountRoots.length > 0 ? (
            <>
              Triptych can see folders inside <code>{mountRoots.join(", ")}</code>.{" "}
            </>
          ) : null}
          Your passphrase encrypts the folder's own tag database in its <code>.triptych</code> folder.
        </p>
        {sourceMessage && <p>{sourceMessage}</p>}
      </section>

      <section aria-labelledby="previews">
        <h2 id="previews">Previews</h2>
        <Toggle
          label="Hover previews"
          hint="Folder popovers and video reels after resting on a tile."
          value={settings.hover_previews}
          onChange={(v) => {
            onChange({ hover_previews: v });
          }}
        />
        <NumberRow
          label="Reel clip length"
          hint="Milliseconds per clip."
          value={settings.reel_clip_ms}
          min={500}
          max={5000}
          step={100}
          onChange={(v) => {
            onChange({ reel_clip_ms: v });
          }}
        />
        <NumberRow
          label="Maximum clips per reel"
          value={settings.reel_max_clips}
          min={1}
          max={10}
          onChange={(v) => {
            onChange({ reel_max_clips: v });
          }}
        />
        <Toggle
          label="Pre-make reels for tiles on screen"
          hint="Applies to Drive videos. Local videos always get reels in the background."
          value={settings.premake_reels}
          onChange={(v) => {
            onChange({ premake_reels: v });
          }}
        />
      </section>

      <section aria-labelledby="layout">
        <h2 id="layout">Layout</h2>
        <Toggle
          label="Show sidebar"
          hint="Toggle with \"
          value={settings.sidebar_visible}
          onChange={(v) => {
            onChange({ sidebar_visible: v });
          }}
        />
        <Toggle
          label="Show hotbar"
          hint="Toggle with H"
          value={settings.hotbar_visible}
          onChange={(v) => {
            onChange({ hotbar_visible: v });
          }}
        />
      </section>

      <section aria-labelledby="advance">
        <h2 id="advance">Auto-advance</h2>
        <Toggle
          label="Advance selection on trash"
          hint="Select the next item automatically when trashing."
          value={settings.auto_advance_trash}
          onChange={(v) => {
            onChange({ auto_advance_trash: v });
          }}
        />
        <Toggle
          label="Advance selection on move"
          hint="Select the next item automatically when moving to another folder."
          value={settings.auto_advance_move}
          onChange={(v) => {
            onChange({ auto_advance_move: v });
          }}
        />
        <Toggle
          label="Advance selection on tagging"
          hint="Select the next item automatically when toggling tags."
          value={settings.auto_advance_tag}
          onChange={(v) => {
            onChange({ auto_advance_tag: v });
          }}
        />
      </section>

      <section aria-labelledby="tags">
        <h2 id="tags">Tags and Groups</h2>
        {tagMessage && <p style={{ color: "var(--hl)" }}>{tagMessage}</p>}

        {/* Existing Groups and Tags */}
        <div style={{ display: "grid", gap: 14, marginBottom: 20 }}>
          {tagGroups.map((g) => {
            const grpTags = tags.filter((t) => t.group_id === g.id);
            return (
              <div
                key={g.id}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--radius)",
                  padding: 12,
                  background: "var(--surface)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                  <strong>
                    {g.name} {g.exclusive ? <span className="chip">exclusive (radio)</span> : null}
                  </strong>
                  <button
                    className="danger"
                    style={{ fontSize: 11, padding: "2px 6px" }}
                    onClick={() => {
                      void send("DELETE", `/api/tag-groups/${String(g.id)}`).then(() => {
                        setTagMessage(`Deleted group ${g.name}`);
                        loadTags();
                      });
                    }}
                  >
                    Delete group
                  </button>
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {grpTags.map((t) => (
                    <span key={t.id} className="tag-badge active" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      {t.color && <span className="dot" style={{ background: t.color }} />}
                      <span>{t.name}</span>
                      {t.pinned_slot && <kbd style={{ fontSize: 10 }}>{t.pinned_slot}</kbd>}
                      {t.implies_important && <span title="Implies important">★</span>}
                      <button
                        type="button"
                        className="ghost"
                        style={{ padding: 0, fontSize: 10, color: "var(--muted)" }}
                        onClick={() => {
                          void send("DELETE", `/api/tags/${String(t.id)}`).then(() => {
                            setTagMessage(`Deleted tag ${t.name}`);
                            loadTags();
                          });
                        }}
                      >
                        ✕
                      </button>
                    </span>
                  ))}
                  {grpTags.length === 0 && <span className="muted" style={{ fontSize: 12 }}>No tags in this group</span>}
                </div>
              </div>
            );
          })}

          {/* Ungrouped tags */}
          <div
            style={{
              border: "1px solid var(--border)",
              borderRadius: "var(--radius)",
              padding: 12,
              background: "var(--surface)",
            }}
          >
            <div style={{ fontWeight: 600, marginBottom: 8 }}>Ungrouped tags</div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {tags
                .filter((t) => t.group_id === null)
                .map((t) => (
                  <span key={t.id} className="tag-badge active" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    {t.color && <span className="dot" style={{ background: t.color }} />}
                    <span>{t.name}</span>
                    {t.pinned_slot && <kbd style={{ fontSize: 10 }}>{t.pinned_slot}</kbd>}
                    {t.implies_important && <span title="Implies important">★</span>}
                    <button
                      type="button"
                      className="ghost"
                      style={{ padding: 0, fontSize: 10, color: "var(--muted)" }}
                      onClick={() => {
                        void send("DELETE", `/api/tags/${String(t.id)}`).then(() => {
                          setTagMessage(`Deleted tag ${t.name}`);
                          loadTags();
                        });
                      }}
                    >
                      ✕
                    </button>
                  </span>
                ))}
            </div>
          </div>
        </div>

        {/* Create Group Form */}
        <form
          className="inline-form"
          style={{ marginBottom: 16 }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!newGroupName.trim()) return;
            send("POST", "/api/tag-groups", {
              name: newGroupName.trim(),
              exclusive: newGroupExclusive,
            })
              .then(() => {
                setTagMessage(`Created group "${newGroupName.trim()}"`);
                setNewGroupName("");
                setNewGroupExclusive(false);
                loadTags();
              })
              .catch(() => { setTagMessage("Failed to create group"); });
          }}
        >
          <input
            type="text"
            placeholder="New group name (e.g. Rating, Status)"
            value={newGroupName}
            onChange={(e) => { setNewGroupName(e.target.value); }}
          />
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={newGroupExclusive}
              onChange={(e) => { setNewGroupExclusive(e.target.checked); }}
            />
            Exclusive
          </label>
          <button type="submit" disabled={!newGroupName.trim()}>
            Add group
          </button>
        </form>

        {/* Create Tag Form */}
        <form
          style={{ display: "grid", gap: 8, marginBottom: 16, padding: 12, border: "1px solid var(--border)", borderRadius: "var(--radius)" }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!newTagName.trim()) return;
            send("POST", "/api/tags", {
              name: newTagName.trim(),
              group_id: newTagGroupId === "" ? null : newTagGroupId,
              color: newTagColor,
              pinned_slot: newTagPinned === "" ? null : newTagPinned,
              implies_important: newTagImplies,
            })
              .then(() => {
                setTagMessage(`Created tag "${newTagName.trim()}"`);
                setNewTagName("");
                setNewTagPinned("");
                setNewTagImplies(false);
                loadTags();
              })
              .catch(() => { setTagMessage("Failed to create tag"); });
          }}
        >
          <div style={{ fontWeight: 600, fontSize: 13 }}>Create new tag</div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input
              type="text"
              placeholder="Tag name"
              value={newTagName}
              onChange={(e) => { setNewTagName(e.target.value); }}
              style={{ flex: 1, minWidth: 140 }}
            />
            <select
              value={newTagGroupId}
              onChange={(e) => { setNewTagGroupId(e.target.value === "" ? "" : Number(e.target.value)); }}
            >
              <option value="">No group</option>
              {tagGroups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
            <input
              type="color"
              value={newTagColor}
              onChange={(e) => { setNewTagColor(e.target.value); }}
              title="Tag color"
              style={{ width: 36, height: 32, padding: 2, background: "transparent", border: "1px solid var(--border)", borderRadius: "var(--radius)" }}
            />
            <select
              value={newTagPinned}
              onChange={(e) => { setNewTagPinned(e.target.value === "" ? "" : Number(e.target.value)); }}
              title="Pinned shortcut slot"
            >
              <option value="">Not pinned</option>
              {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((slot) => (
                <option key={slot} value={slot}>
                  Slot {slot}
                </option>
              ))}
            </select>
            <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={newTagImplies}
                onChange={(e) => { setNewTagImplies(e.target.checked); }}
              />
              ★ Implies important
            </label>
            <button type="submit" disabled={!newTagName.trim()} className="primary">
              Create tag
            </button>
          </div>
        </form>

        {/* Merge Tags Tool */}
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (mergeSource === "" || mergeTarget === "" || mergeSource === mergeTarget) return;
            send("POST", "/api/tags/merge", {
              source_tag_id: mergeSource,
              target_tag_id: mergeTarget,
            })
              .then(() => {
                setTagMessage("Tags merged successfully");
                setMergeSource("");
                setMergeTarget("");
                loadTags();
              })
              .catch(() => { setTagMessage("Failed to merge tags"); });
          }}
        >
          <span style={{ fontSize: 13, alignSelf: "center" }}>Merge:</span>
          <select
            value={mergeSource}
            onChange={(e) => { setMergeSource(e.target.value === "" ? "" : Number(e.target.value)); }}
          >
            <option value="">Source tag…</option>
            {tags.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <span style={{ fontSize: 13, alignSelf: "center" }}>into:</span>
          <select
            value={mergeTarget}
            onChange={(e) => { setMergeTarget(e.target.value === "" ? "" : Number(e.target.value)); }}
          >
            <option value="">Target tag…</option>
            {tags.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <button type="submit" disabled={mergeSource === "" || mergeTarget === "" || mergeSource === mergeTarget}>
            Merge tags
          </button>
        </form>
      </section>

      <section aria-labelledby="errors" ref={errorsRef}>
        <h2 id="errors">Files that couldn't be read</h2>
        {errors.length === 0 ? (
          <p className="muted">None.</p>
        ) : (
          <ul className="errors">
            {errors.map((e) => (
              <li key={e.id}>
                <code>{e.path}</code> — {e.error}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
