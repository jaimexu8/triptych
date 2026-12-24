import { useEffect, useRef, useState } from "react";
import { ApiError, getJson, send } from "../api";
import type { Settings } from "../library/types";
import { GoogleDriveSection } from "./GoogleDriveSection";
import { HotkeysSection } from "./HotkeysSection";
import { TagsSection } from "./TagsSection";

interface Props {
  settings: Settings;
  anchor: string | null;
  importEnabled: boolean;
  onChange: (changes: Partial<Settings>) => void;
  onLock: () => void;
  onQuit: (() => void) | null;
  onTagsChanged: () => void;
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

export function SettingsPage({ settings, anchor, importEnabled, onChange, onLock, onQuit, onTagsChanged }: Props) {
  const [errors, setErrors] = useState<IndexError[]>([]);
  const [passOpen, setPassOpen] = useState(false);
  const [oldPass, setOldPass] = useState("");
  const [newPass, setNewPass] = useState("");
  const [passMessage, setPassMessage] = useState<string | null>(null);
  const errorsRef = useRef<HTMLElement>(null);

  useEffect(() => {
    let cancelled = false;
    getJson<{ errors: IndexError[] }>("/api/errors")
      .then((e) => {
        if (cancelled) return;
        setErrors(e.errors);
        if (anchor === "errors") errorsRef.current?.scrollIntoView();
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [anchor]);

  return (
    <div className="settings">
      <h1>Settings</h1>

      <section aria-labelledby="security">
        <h2 id="security">Security</h2>
        <div className="setting-row">
          <span className="label">
            Encrypted vault
            <small>Catalog and thumbnails are encrypted with your passphrase.</small>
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
        {passOpen ? (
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
                  setPassOpen(false);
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
            <span className="setting-controls">
              <input
                type="password"
                placeholder="Current"
                aria-label="Current passphrase"
                autoComplete="off"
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
              <button type="submit" className="primary" disabled={!oldPass || newPass.length < 8}>
                Change
              </button>
              <button
                type="button"
                onClick={() => {
                  setOldPass("");
                  setNewPass("");
                  setPassMessage(null);
                  setPassOpen(false);
                }}
              >
                Cancel
              </button>
            </span>
          </form>
        ) : (
          <div className="setting-row">
            <span className="label">
              Passphrase
              {passMessage && <small>{passMessage}</small>}
            </span>
            <span className="setting-controls">
              <button
                type="button"
                onClick={() => {
                  setPassMessage(null);
                  setPassOpen(true);
                }}
              >
                Change passphrase
              </button>
            </span>
          </div>
        )}
        <div className="setting-row">
          <span className="label">{onQuit ? "Lock or quit" : "Lock"}</span>
          <span className="setting-controls">
            <button type="button" onClick={onLock}>
              Lock now
            </button>
            {onQuit && (
              <button type="button" onClick={onQuit}>
                Quit Triptych
              </button>
            )}
          </span>
        </div>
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

      {importEnabled && (
        <section aria-labelledby="import-settings">
          <h2 id="import-settings">Import</h2>
          <TextRow
            label="Import folder"
            hint="Folder in My Drive for imported links, one subfolder each."
            placeholder="Imports"
            value={settings.import_folder}
            onChange={(v) => {
              onChange({ import_folder: v || "Imports" });
            }}
          />
        </section>
      )}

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
          hint="Build hover preview reels for visible videos in the background."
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
