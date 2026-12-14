import { useCallback, useEffect, useState } from "react";
import { Star } from "lucide-react";
import { ApiError, getJson, send } from "../api";
import { formatBytes, formatCount } from "../library/format";
import type { LocalSyncProgress, Tag } from "../library/types";

type SyncMode = "remote" | "selected" | "everything";

interface SyncScope {
  mode: SyncMode;
  favorites: boolean;
  tag_ids: number[];
  include_archive: boolean;
}

interface Estimate {
  files: number;
  total_bytes: number;
  local_bytes: number;
  remaining_bytes: number;
  archive_files: number;
  archive_bytes: number;
  drive_bytes: number;
  drive_archive_bytes: number;
}

interface LocalSync {
  scope: SyncScope;
  estimate: Estimate;
  progress: LocalSyncProgress | null;
}

interface BlobDir {
  path: string | null;
  default: boolean;
  suggestion: string | null;
  drive_label: string | null;
  free_bytes: number | null;
  total_bytes: number | null;
  stored_files: number;
  stored_bytes: number;
  can_change: boolean;
  pending_move: string | null;
  mount_roots: string[];
}

const DEFAULT_DIR = "~/Triptych/vault";

function freeText(dir: BlobDir): string {
  if (dir.free_bytes == null) return "";
  return `${formatBytes(dir.free_bytes)} free on ${dir.drive_label ?? "that drive"}`;
}

const MODES: { mode: SyncMode; label: string }[] = [
  { mode: "remote", label: "Remote only" },
  { mode: "selected", label: "Keep selected local" },
  { mode: "everything", label: "Keep everything local" },
];

async function detail(error: unknown): Promise<string> {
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

function describeEstimate(estimate: Estimate, scope: SyncScope): string {
  if (scope.mode === "remote" && estimate.files === 0) return "Nothing is kept local. Files download when you open them.";
  const parts = [
    `${formatCount(estimate.files)} file${estimate.files === 1 ? "" : "s"}`,
    `${formatBytes(estimate.local_bytes)} already local`,
    `${formatBytes(estimate.remaining_bytes)} to download`,
  ];
  parts.push(scope.include_archive ? `Archive included (${formatBytes(estimate.archive_bytes)})` : "Archive left out");
  return parts.join(" · ");
}

function sameScope(a: SyncScope, b: SyncScope): boolean {
  return (
    a.mode === b.mode &&
    a.favorites === b.favorites &&
    a.include_archive === b.include_archive &&
    a.tag_ids.length === b.tag_ids.length &&
    a.tag_ids.every((t) => b.tag_ids.includes(t))
  );
}

export function LocalSyncSection() {
  const [sync, setSync] = useState<LocalSync | null>(null);
  const [draft, setDraft] = useState<SyncScope | null>(null);
  const [estimated, setEstimated] = useState<{ scope: SyncScope; estimate: Estimate } | null>(null);
  const [tags, setTags] = useState<Tag[]>([]);
  const [blobDir, setBlobDir] = useState<BlobDir | null>(null);
  const [newDir, setNewDir] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);
  const [askWhere, setAskWhere] = useState<SyncScope | null>(null);

  const refresh = useCallback(() => {
    getJson<LocalSync>("/api/drive/local-sync")
      .then((s) => {
        setSync(s);
        setDraft((d) => d ?? s.scope);
      })
      .catch(() => undefined);
    getJson<BlobDir>("/api/storage/blob-dir")
      .then(setBlobDir)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    refresh();
    getJson<{ tags: Tag[] }>("/api/tags")
      .then((r) => {
        setTags(r.tags);
      })
      .catch(() => undefined);
    const timer = window.setInterval(() => {
      getJson<LocalSync>("/api/drive/local-sync")
        .then(setSync)
        .catch(() => undefined);
    }, 3000);
    return () => {
      window.clearInterval(timer);
    };
  }, [refresh]);

  useEffect(() => {
    if (!draft || !sync || sameScope(draft, sync.scope)) return;
    let cancelled = false;
    send<Estimate>("POST", "/api/drive/local-sync/estimate", draft)
      .then((estimate) => {
        if (!cancelled) setEstimated({ scope: draft, estimate });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [draft, sync]);

  const apply = async (scope: SyncScope) => {
    setMessage(null);
    try {
      const updated = await send<LocalSync>("PUT", "/api/drive/local-sync", scope);
      setSync(updated);
      setDraft(updated.scope);
    } catch (e) {
      setMessage(await detail(e));
    }
  };

  const change = (changes: Partial<SyncScope>) => {
    if (!draft) return;
    const next = { ...draft, ...changes };
    setDraft(next);
    const firstDownload =
      next.mode !== "remote" && blobDir?.default && blobDir.suggestion && blobDir.stored_files === 0 && blobDir.can_change;
    if (firstDownload) {
      setAskWhere(next);
      return;
    }
    if (next.mode !== "everything") void apply(next);
  };

  const pickWhere = async (path: string | null) => {
    const scope = askWhere;
    setAskWhere(null);
    if (!scope) return;
    if (scope.mode !== "everything") await apply(scope);
    if (path) await chooseDir(path);
  };

  const togglePause = async () => {
    if (!sync?.progress) return;
    try {
      setSync(await send<LocalSync>("POST", "/api/drive/local-sync/pause", { paused: !sync.progress.paused }));
    } catch (e) {
      setMessage(await detail(e));
    }
  };

  const chooseDir = async (path: string | null) => {
    setMessage(null);
    try {
      const res = await send<{ path: string | null; restarting: boolean }>("PUT", "/api/storage/blob-dir", { path });
      if (res.restarting) {
        setRestarting(true);
        waitForRestart();
      } else {
        refresh();
      }
    } catch (e) {
      setMessage(await detail(e));
    }
  };

  if (!sync || !draft) return null;
  const moving = blobDir != null && blobDir.stored_files > 0;
  const preview =
    estimated && !sameScope(draft, sync.scope) && sameScope(estimated.scope, draft) ? estimated.estimate : null;
  const pendingEverything = draft.mode === "everything" && sync.scope.mode !== "everything";
  const shown = preview ?? sync.estimate;
  const progress = sync.progress;

  return (
    <div className="local-sync" aria-label="Local copies">
      <div className="setting-row">
        <span className="label">
          Keep files local
          <small>Local copies open instantly and work offline. Uploads to Drive can trail behind.</small>
        </span>
        <div className="segmented" role="group" aria-label="Keep files local">
          {MODES.map(({ mode, label }) => (
            <button
              key={mode}
              type="button"
              aria-pressed={draft.mode === mode}
              onClick={() => {
                change({ mode });
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {draft.mode === "selected" && (
        <div className="setting-row local-sync-picks">
          <span className="label">
            What to keep
            <small>Anything that is a Favorite or has one of these tags.</small>
          </span>
          <div className="tag-chips local-sync-chips">
            <button
              type="button"
              className="tag-badge"
              aria-pressed={draft.favorites}
              onClick={() => {
                change({ favorites: !draft.favorites });
              }}
            >
              <Star size={12} strokeWidth={1.75} fill={draft.favorites ? "currentColor" : "none"} aria-hidden="true" />
              <span>Favorites</span>
            </button>
            {tags.map((t) => {
              const on = draft.tag_ids.includes(t.id);
              return (
                <button
                  key={t.id}
                  type="button"
                  className="tag-badge"
                  aria-pressed={on}
                  onClick={() => {
                    change({ tag_ids: on ? draft.tag_ids.filter((id) => id !== t.id) : [...draft.tag_ids, t.id] });
                  }}
                >
                  {t.path}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {draft.mode !== "remote" && (
        <label className="setting-row">
          <span className="label">
            Include Archive
            <small>Off keeps the Drive Archive folder remote, so it doesn't fill the disk.</small>
          </span>
          <input
            type="checkbox"
            aria-label="Include Archive"
            checked={draft.include_archive}
            onChange={(e) => {
              change({ include_archive: e.target.checked });
            }}
          />
        </label>
      )}

      {askWhere && blobDir?.suggestion && (
        <div className="local-sync-warning" role="alert" aria-label="Where to keep local copies">
          <p>
            Where should local copies go? <code>{DEFAULT_DIR}</code> is on the WSL disk
            {blobDir.free_bytes != null ? ` (${freeText(blobDir)})` : ""}.
          </p>
          <span style={{ display: "flex", gap: 8 }}>
            <button type="button" onClick={() => void pickWhere(blobDir.suggestion)}>
              Use {blobDir.suggestion}
            </button>
            <button type="button" onClick={() => void pickWhere(null)}>
              Keep in {DEFAULT_DIR}
            </button>
            <button
              type="button"
              onClick={() => {
                setAskWhere(null);
                setDraft(sync.scope);
              }}
            >
              Cancel
            </button>
          </span>
        </div>
      )}

      {!askWhere && pendingEverything && preview && (
        <div className="local-sync-warning" role="alert">
          <p>
            This downloads all of My Drive{draft.include_archive ? ", Archive included" : ""}:{" "}
            <strong>{formatBytes(preview.remaining_bytes)}</strong> still to download into{" "}
            <code>{blobDir?.path ?? DEFAULT_DIR}</code>
            {blobDir?.free_bytes != null ? ` (${freeText(blobDir)})` : ""}.
          </p>
          {blobDir?.free_bytes != null && preview.remaining_bytes > blobDir.free_bytes && (
            <p className="warning">
              That is more than the free space there. Downloads stop when 5 GB is left; choose a bigger drive below.
            </p>
          )}
          <span style={{ display: "flex", gap: 8 }}>
            <button type="button" onClick={() => void apply(draft)}>
              Keep everything local
            </button>
            <button
              type="button"
              onClick={() => {
                setDraft(sync.scope);
              }}
            >
              Cancel
            </button>
          </span>
        </div>
      )}

      <div className="setting-row">
        <span className="label">
          {preview ? "If you apply this" : "Kept local"}
          <small data-testid="local-sync-estimate">{describeEstimate(shown, draft)}</small>
        </span>
        {progress && (sync.scope.mode !== "remote" || progress.remaining_files > 0) && (
          <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <small className="muted">
              {progress.paused
                ? "Paused"
                : progress.low_space
                  ? `Stopped: ${blobDir?.drive_label ?? "the drive"} is almost full (5 GB is kept free)`
                  : progress.remaining_files > 0
                  ? `${formatCount(progress.remaining_files)} left (${formatBytes(progress.remaining_bytes)})`
                  : "Up to date"}
              {progress.last_error ? ` · last error: ${progress.last_error}` : ""}
            </small>
            <button type="button" onClick={() => void togglePause()}>
              {progress.paused ? "Resume" : "Pause"}
            </button>
          </span>
        )}
      </div>

      {blobDir && (
        <div className="setting-row">
          <span className="label">
            Blob directory
            <small>
              <code>{blobDir.path ?? `${DEFAULT_DIR} (default)`}</code>
              {blobDir.free_bytes != null ? ` · ${freeText(blobDir)}` : ""}
              {` · ${formatCount(blobDir.stored_files)} files, ${formatBytes(blobDir.stored_bytes)} stored`}
            </small>
            <small>Encrypted at rest. The catalog and thumbnails stay in ~/Triptych.</small>
            {moving && blobDir.can_change && (
              <small>
                Changing it moves the {formatBytes(blobDir.stored_bytes)} already stored. Triptych restarts and is
                unavailable until the move finishes; the terminal running ./triptych shows progress.
              </small>
            )}
          </span>
          {blobDir.can_change && !restarting && (
            <form
              style={{ display: "flex", gap: 6 }}
              onSubmit={(e) => {
                e.preventDefault();
                void chooseDir(newDir.trim() || null);
              }}
            >
              <input
                type="text"
                aria-label="Blob directory"
                placeholder={blobDir.suggestion ?? "/mnt/d/Triptych/vault"}
                value={newDir}
                style={{ width: 220 }}
                onChange={(e) => {
                  setNewDir(e.target.value);
                }}
              />
              {blobDir.suggestion && !newDir && (
                <button
                  type="button"
                  onClick={() => {
                    setNewDir(blobDir.suggestion ?? "");
                  }}
                >
                  Use suggestion
                </button>
              )}
              <button type="submit" disabled={!newDir.trim()}>
                {moving ? "Move files and restart" : "Use and restart"}
              </button>
            </form>
          )}
          {restarting && (
            <span className="muted">
              {moving ? "Moving local copies, then restarting… (progress in the terminal)" : "Restarting Triptych…"}
            </span>
          )}
          {!blobDir.can_change && !restarting && (
            <small className="muted" style={{ maxWidth: 260, textAlign: "right", flex: "none" }}>
              {blobDir.pending_move
                ? "A move is waiting for Triptych to restart."
                : "Run ./triptych blob-dir set <path> to change it."}
            </small>
          )}
        </div>
      )}

      {message && <p className="muted">{message}</p>}
    </div>
  );
}

function waitForRestart() {
  let wentDown = false;
  const probe = () => {
    fetch("/api/session", { cache: "no-store" })
      .then((r) => {
        if (r.ok && wentDown) window.location.reload();
        else window.setTimeout(probe, 1000);
      })
      .catch(() => {
        wentDown = true;
        window.setTimeout(probe, 1000);
      });
  };
  probe();
}
