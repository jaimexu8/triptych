import { useEffect, useRef, useState } from "react";
import { ApiError, getJson, send } from "../api";
import { formatCount, formatDate } from "../library/format";
import type { Settings, Source } from "../library/types";
import { GoogleDriveSection } from "./GoogleDriveSection";
import { HotkeysSection } from "./HotkeysSection";
import { TagsSection } from "./TagsSection";

interface Props {
  settings: Settings;
  anchor: string | null;
  onChange: (changes: Partial<Settings>) => void;
  onLock: () => void;
  onQuit: (() => void) | null;
  onEmptyTrash: () => void;
  onTagsChanged: () => void;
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

function TextRow(props: {
  label: string;
  hint?: string;
  placeholder?: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const [draft, setDraft] = useState(props.value);
  const [lastProp, setLastProp] = useState(props.value);
  if (props.value !== lastProp) {
    setLastProp(props.value);
    setDraft(props.value);
  }
  const commit = () => {
    const trimmed = draft.trim();
    if (trimmed !== props.value) props.onChange(trimmed);
  };
  return (
    <label className="setting-row">
      <span className="label">
        {props.label}
        {props.hint && <small>{props.hint}</small>}
      </span>
      <input
        type="text"
        placeholder={props.placeholder}
        value={draft}
        style={{ width: 240 }}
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

export function SettingsPage({ settings, anchor, onChange, onLock, onQuit, onEmptyTrash, onTagsChanged }: Props) {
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
          <span className="label">{onQuit ? "Lock or quit" : "Lock or empty trash"}</span>
          <span style={{ display: "flex", gap: 6 }}>
            <button onClick={onLock}>Lock now</button>
            {onQuit ? (
              <button onClick={onQuit}>Quit Triptych</button>
            ) : (
              <button onClick={onEmptyTrash}>Empty trash</button>
            )}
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

      <GoogleDriveSection settings={settings} onChange={onChange} />

      <section aria-labelledby="performance">
        <h2 id="performance">Performance</h2>
        <div className="setting-row">
          <span className="label">
            Background work
            <small>
              {settings.performance === "throughput"
                ? "Bulk downloads, extracts and exports use most of the machine. Triptych still adapts to load."
                : "Bulk work leaves a reserve so the desktop and opening files stay snappy."}
            </small>
          </span>
          <div className="segmented" role="group" aria-label="Background work">
            <button
              type="button"
              aria-pressed={settings.performance === "reserve"}
              onClick={() => {
                onChange({ performance: "reserve" });
              }}
            >
              Leave a reserve
            </button>
            <button
              type="button"
              aria-pressed={settings.performance === "throughput"}
              onClick={() => {
                onChange({ performance: "throughput" });
              }}
            >
              Prefer throughput
            </button>
          </div>
        </div>
      </section>

      <section aria-labelledby="export-settings">
        <h2 id="export-settings">Export</h2>
        <TextRow
          label="Drive export folder"
          hint="Folder in My Drive where exports are uploaded by default."
          placeholder="Triptych Exports"
          value={settings.drive_export_folder}
          onChange={(v) => {
            onChange({ drive_export_folder: v || "Triptych Exports" });
          }}
        />
        <TextRow
          label="Local export folder"
          hint="Leave blank to ask each time. Local exports are saved as normal unencrypted files."
          placeholder="/Users/you/Exports"
          value={settings.local_export_dir}
          onChange={(v) => {
            onChange({ local_export_dir: v });
          }}
        />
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

      <HotkeysSection settings={settings} onChange={onChange} />

      <TagsSection onChanged={onTagsChanged} />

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
