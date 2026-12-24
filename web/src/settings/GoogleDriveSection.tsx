import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { formatBytes, formatDate } from "../library/format";
import type { DriveStatus, Settings } from "../library/types";
import { LocalSyncSection } from "./LocalSyncSection";

interface DriveStorage {
  pinned_bytes: number;
  cached_bytes: number;
  thumb_bytes: number;
  cache_limit_bytes: number;
  pinned_folders: string[];
  keep_important_offline: boolean;
  warmer: {
    important_count: number;
    protected_bytes: number;
    missing_thumbs: number;
    missing_reels: number;
    missing_displays: number;
    estimated_download_bytes: number;
  } | null;
}

export function GoogleDriveSection({
  settings,
  onChange,
}: {
  settings: Settings;
  onChange: (changes: Partial<Settings>) => void;
}) {
  const [status, setStatus] = useState<DriveStatus | null>(null);
  const [storage, setStorage] = useState<DriveStorage | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [freeing, setFreeing] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [clientJson, setClientJson] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const refresh = () => {
    getJson<DriveStatus>("/api/drive")
      .then(setStatus)
      .catch(() => undefined);
    getJson<DriveStorage>("/api/drive/storage")
      .then(setStorage)
      .catch(() => undefined);
  };

  useEffect(() => {
    refresh();
  }, []);

  const onSync = async () => {
    setSyncing(true);
    setMessage(null);
    try {
      const res = await send<DriveStatus>("POST", "/api/drive/sync");
      setStatus(res);
      refresh();
    } catch {
      setMessage("Could not sync with Google Drive.");
    } finally {
      setSyncing(false);
    }
  };

  const onFreeSpace = async () => {
    setFreeing(true);
    setMessage(null);
    try {
      const res = await send<{ freed_assets: number; freed_files: number; freed_bytes: number }>(
        "POST",
        "/api/drive/free-space",
      );
      setMessage(
        `Freed ${String(res.freed_files)} cached files and ${String(res.freed_assets)} thumbnails (${formatBytes(res.freed_bytes)}).`,
      );
      refresh();
    } catch {
      setMessage("Failed to free up space.");
    } finally {
      setFreeing(false);
    }
  };

  const updateStorage = async (changes: { cache_limit_bytes?: number; keep_important_offline?: boolean }) => {
    setStorage((prev) => (prev ? { ...prev, ...changes } : null));
    try {
      const updated = await send<DriveStorage>("PUT", "/api/drive/storage", changes);
      setStorage(updated);
    } catch {
      setMessage("Could not update storage settings.");
      refresh();
    }
  };

  const onConnect = async () => {
    if (!clientJson.trim()) {
      setMessage("Paste or choose your Google OAuth Desktop client JSON first.");
      return;
    }
    setConnecting(true);
    setMessage(null);
    try {
      const res = await send<{ auth_url: string }>("POST", "/api/drive/oauth/start", { client_json: clientJson });
      window.location.assign(res.auth_url);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not start Google Drive sign-in.");
      setConnecting(false);
    }
  };

  const onSignInAgain = async () => {
    setConnecting(true);
    setMessage(null);
    try {
      const res = await send<{ auth_url: string }>("POST", "/api/drive/oauth/restart");
      window.location.assign(res.auth_url);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not start Google Drive sign-in.");
      setConnecting(false);
    }
  };

  const onPickClientFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    file
      .text()
      .then((text) => {
        setClientJson(text);
        setMessage(null);
      })
      .catch(() => {
        setMessage("Could not read the selected file.");
      });
  };

  const onDisconnect = async () => {
    setDisconnecting(true);
    setMessage(null);
    try {
      const res = await send<DriveStatus>("POST", "/api/drive/disconnect");
      setStatus(res);
      setStorage(null);
      setMessage("Signed out of Google Drive.");
    } catch {
      setMessage("Could not sign out of Google Drive.");
    } finally {
      setDisconnecting(false);
    }
  };

  return (
    <section aria-labelledby="drive">
      <h2 id="drive">Google Drive</h2>

      {!status?.connected ? (
        <div>
          <p className="muted">
            Google Drive is not connected. Load a Desktop OAuth client JSON from Google Cloud Console to sign in.
          </p>
          <div className="setting-row">
            <label className="label" htmlFor="drive-oauth-file">
              OAuth client JSON file
              <small>Downloaded from Google Cloud Console (Desktop app client ID).</small>
            </label>
            <input id="drive-oauth-file" type="file" accept=".json,application/json" onChange={onPickClientFile} />
          </div>
          <div style={{ marginTop: 8 }}>
            <textarea
              aria-label="OAuth client JSON"
              rows={4}
              style={{ width: "100%", fontFamily: "monospace", fontSize: 12 }}
              placeholder='{"installed":{"client_id":"...","client_secret":"..."}}'
              value={clientJson}
              onChange={(e) => {
                setClientJson(e.target.value);
              }}
            />
          </div>
          <div style={{ marginTop: 8 }}>
            <button onClick={() => void onConnect()} disabled={connecting || !clientJson.trim()}>
              {connecting ? "Redirecting to Google…" : "Connect Google Drive"}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="setting-row">
            <span className="label">
              Account
              <small>
                {status.account ?? "Connected"}
                {status.synced_at ? ` · Last synced ${formatDate(status.synced_at)}` : ""}
                {status.waiting > 0 ? ` · ${String(status.waiting)} waiting` : ""}
                {status.unsaved.length > 0 ? ` · Not on Drive: ${status.unsaved.join(", ")}` : ""}
                {status.blocked_by === "full" ? " · Google Drive is full" : ""}
                {status.blocked_by === "sign_in" ? " · Google sign-in expired" : ""}
                {!status.blocked_by && status.last_error ? ` · Error: ${status.last_error}` : ""}
              </small>
            </span>
            <div style={{ display: "flex", gap: 8 }}>
              {status.blocked_by === "sign_in" && (
                <button onClick={() => void onSignInAgain()} disabled={connecting}>
                  {connecting ? "Redirecting to Google…" : "Sign in again"}
                </button>
              )}
              <button onClick={() => void onSync()} disabled={syncing}>
                {syncing ? "Syncing…" : "Sync now"}
              </button>
              <button className="danger" onClick={() => void onDisconnect()} disabled={disconnecting}>
                {disconnecting ? "Signing out…" : "Sign out"}
              </button>
            </div>
          </div>

          <LocalSyncSection />

          {storage && (
            <>
              <div className="setting-row">
                <span className="label">
                  Storage breakdown
                  <small>
                    {formatBytes(storage.pinned_bytes)} pinned · {formatBytes(storage.cached_bytes)} cached ·{" "}
                    {formatBytes(storage.thumb_bytes)} thumbnails
                  </small>
                </span>
                <button onClick={() => void onFreeSpace()} disabled={freeing}>
                  {freeing ? "Freeing…" : "Free up space"}
                </button>
              </div>

              {storage.warmer && (
                <div className="setting-row">
                  <span className="label">
                    Protected cache & budget meter
                    <small>
                      {String(storage.warmer.important_count)} important items ({formatBytes(storage.warmer.protected_bytes)} protected)
                      {storage.warmer.estimated_download_bytes > 0
                        ? ` · ~${formatBytes(storage.warmer.estimated_download_bytes)} to download (${String(storage.warmer.missing_thumbs)} thumbs, ${String(storage.warmer.missing_reels)} reels, ${String(storage.warmer.missing_displays)} previews)`
                        : " · all assets ready"}
                    </small>
                  </span>
                </div>
              )}

              <label className="setting-row">
                <span className="label">
                  Cache limit
                  <small>Maximum size for automatically cached drive files. Favorites are protected.</small>
                </span>
                <select
                  aria-label="Cache limit"
                  value={String(storage.cache_limit_bytes)}
                  onChange={(e) => {
                    void updateStorage({ cache_limit_bytes: Number(e.target.value) });
                  }}
                >
                  <option value="0">Unlimited</option>
                  <option value="524288000">500 MB</option>
                  <option value="1073741824">1 GB</option>
                  <option value="2147483648">2 GB (Default)</option>
                  <option value="5368709120">5 GB</option>
                  <option value="10737418240">10 GB</option>
                </select>
              </label>

              <label className="setting-row">
                <span className="label">
                  Prepare favorite previews
                  <small>Make thumbnails, reels and preview copies for Favorites ahead of time.</small>
                </span>
                <input
                  type="checkbox"
                  aria-label="Prepare favorite previews"
                  checked={storage.keep_important_offline}
                  onChange={(e) => {
                    void updateStorage({ keep_important_offline: e.target.checked });
                  }}
                />
              </label>
            </>
          )}

          <label className="setting-row">
            <span className="label">
              Poll interval
              <small>Seconds between checks for changes on Google Drive.</small>
            </span>
            <input
              type="number"
              aria-label="Poll interval"
              min={15}
              max={3600}
              value={settings.drive_poll_seconds}
              style={{ width: 90 }}
              onChange={(e) => {
                const val = Number(e.target.value);
                if (Number.isFinite(val) && val >= 15 && val <= 3600) {
                  onChange({ drive_poll_seconds: val });
                }
              }}
            />
          </label>
        </>
      )}

      {message && <p className="muted" style={{ marginTop: 8 }}>{message}</p>}
    </section>
  );
}
