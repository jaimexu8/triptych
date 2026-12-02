import { useCallback, useEffect, useMemo, useState } from "react";
import { getJson, send } from "../api";
import { formatBytes, formatCount } from "./format";
import type { Crumb } from "./types";
import { listZipSubpath, type ZipEntry } from "./zipTree";
import { Loading } from "./Loading";

interface ZipBrowseResponse {
  media_id: number;
  name: string;
  folder_id: number | null;
  breadcrumb: Crumb[];
  counts: { image: number; video: number; other: number };
  total: number;
  total_bytes: number;
  entries: ZipEntry[];
}

interface ZipViewProps {
  mediaId: number;
  subpath: string;
  entryPath: string | null;
  thumbSize: number;
  onSubpathChange: (nextSubpath: string) => void;
  onEntryChange: (nextEntryPath: string | null) => void;
  onExitToFolder: (folderId: number | null) => void;
  onExtracted: (message: string) => void;
}

export function ZipView({
  mediaId,
  subpath,
  entryPath,
  thumbSize,
  onSubpathChange,
  onEntryChange,
  onExitToFolder,
  onExtracted,
}: ZipViewProps) {
  const [data, setData] = useState<ZipBrowseResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [password, setPassword] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getJson<ZipBrowseResponse>(`/api/zip/${String(mediaId)}/browse`)
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Could not open zip archive");
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mediaId]);

  const listing = useMemo(
    () => listZipSubpath(data?.entries ?? [], subpath),
    [data?.entries, subpath],
  );

  const viewerIndex = useMemo(() => {
    if (!entryPath) return null;
    const idx = listing.files.findIndex((f) => f.path === entryPath);
    return idx >= 0 ? idx : null;
  }, [entryPath, listing.files]);

  const navigateSubpath = useCallback(
    (next: string) => {
      onSubpathChange(next);
    },
    [onSubpathChange],
  );

  const goUp = useCallback(() => {
    if (viewerIndex !== null) {
      onEntryChange(null);
      return;
    }
    if (!subpath) {
      onExitToFolder(data?.folder_id ?? null);
      return;
    }
    const parts = subpath.split("/").filter(Boolean);
    parts.pop();
    navigateSubpath(parts.join("/"));
  }, [viewerIndex, subpath, onEntryChange, onExitToFolder, data?.folder_id, navigateSubpath]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (viewerIndex !== null) {
        if (e.key === "Escape" || e.key === "ArrowUp") {
          e.preventDefault();
          onEntryChange(null);
        } else if (e.key === "ArrowLeft" && viewerIndex > 0) {
          e.preventDefault();
          const prev = listing.files[viewerIndex - 1];
          if (prev) onEntryChange(prev.path);
        } else if (e.key === "ArrowRight" && viewerIndex < listing.files.length - 1) {
          e.preventDefault();
          const next = listing.files[viewerIndex + 1];
          if (next) onEntryChange(next.path);
        }
      } else if (e.key === "Backspace" || e.key === "Escape") {
        e.preventDefault();
        goUp();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [viewerIndex, listing.files, onEntryChange, goUp]);

  const entryQuery = (entryPath: string) => {
    const params = new URLSearchParams({ entry: entryPath });
    if (password) params.set("password", password);
    return params.toString();
  };

  const extractAll = async () => {
    if (!data || extracting) return;
    setExtracting(true);
    try {
      const res = await send<{ extracted_files: number; folder_name: string }>(
        "POST",
        `/api/zip/${String(mediaId)}/extract`,
        { media_only: true, password: password || null },
      );
      onExtracted(`Extracted ${String(res.extracted_files)} files to ${res.folder_name}`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Extraction failed");
    } finally {
      setExtracting(false);
    }
  };

  const extractOne = async (entry: ZipEntry) => {
    if (extracting) return;
    setExtracting(true);
    try {
      const res = await send<{ name: string }>("POST", `/api/zip/${String(mediaId)}/extract-entry`, {
        entry: entry.path,
        password: password || null,
      });
      onExtracted(`Extracted ${res.name}`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Extraction failed");
    } finally {
      setExtracting(false);
    }
  };

  const hasEncrypted = useMemo(() => (data?.entries ?? []).some((e) => e.encrypted), [data?.entries]);

  if (loading) return <Loading label="Opening zip archive…" />;
  if (error && !data) {
    return (
      <div className="empty">
        <p>{error}</p>
        <button type="button" onClick={() => { onExitToFolder(null); }}>
          Back
        </button>
      </div>
    );
  }
  if (!data) return null;

  const activeFile = viewerIndex !== null ? listing.files[viewerIndex] : undefined;

  return (
    <div style={{ display: "flex", flexDirection: "column", flex: 1, minWidth: 0, height: "100%", overflow: "hidden" }}>
      <div
        className="topbar"
        style={{ borderBottom: "1px solid var(--border)", gap: 8, flexWrap: "wrap" }}
        aria-label="Archive navigation"
      >
        <button type="button" onClick={goUp} title="Up a level (Esc / Backspace)">
          ← Up
        </button>
        <nav className="crumbs" aria-label="Archive path" style={{ display: "flex", alignItems: "center", gap: 4 }}>
          {data.breadcrumb.map((c) => (
            <span key={c.id} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <button
                type="button"
                className="ghost"
                onClick={() => {
                  onExitToFolder(c.id);
                }}
              >
                {c.name}
              </button>
              <span className="muted">/</span>
            </span>
          ))}
          <button
            type="button"
            className="ghost"
            style={{ fontWeight: listing.breadcrumbs.length === 0 ? 600 : 400 }}
            onClick={() => {
              navigateSubpath("");
            }}
          >
            {data.name}
          </button>
          {listing.breadcrumbs.map((crumb, i) => (
            <span key={crumb.subpath} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <span className="muted">/</span>
              <button
                type="button"
                className="ghost"
                style={{ fontWeight: i === listing.breadcrumbs.length - 1 ? 600 : 400 }}
                onClick={() => {
                  navigateSubpath(crumb.subpath);
                }}
              >
                {crumb.label}
              </button>
            </span>
          ))}
        </nav>

        <span className="spacer" />

        <span className="muted" style={{ fontSize: 12 }}>
          Read-only archive · {formatCount(data.counts.image)} images, {formatCount(data.counts.video)} videos ·{" "}
          {formatBytes(data.total_bytes)}
        </span>

        {hasEncrypted && (
          <input
            type="password"
            aria-label="Zip password"
            placeholder="Archive password…"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
            }}
            style={{ width: 150 }}
          />
        )}

        <button type="button" disabled={extracting} onClick={() => void extractAll()}>
          {extracting ? "Extracting…" : "Extract all"}
        </button>
      </div>

      {error && (
        <div className="muted" style={{ padding: "6px 12px", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      {activeFile ? (
        <div style={{ display: "flex", flexDirection: "column", flex: 1, minHeight: 0 }}>
          <div
            className="focus-stage"
            style={{
              flex: 1,
              minHeight: 0,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              padding: 16,
              overflow: "hidden",
            }}
          >
            {activeFile.type === "image" ? (
              <img
                key={activeFile.path}
                src={`/api/zip/${String(mediaId)}/entry/raw?${entryQuery(activeFile.path)}`}
                alt={activeFile.name}
                style={{ maxWidth: "100%", maxHeight: "100%", objectFit: "contain" }}
              />
            ) : activeFile.type === "video" ? (
              <video
                key={activeFile.path}
                src={`/api/zip/${String(mediaId)}/entry/raw?${entryQuery(activeFile.path)}`}
                controls
                autoPlay
                playsInline
                style={{ maxWidth: "100%", maxHeight: "100%" }}
              />
            ) : (
              <div className="placeholder" style={{ width: 240 }}>
                {activeFile.ext || "file"} ({formatBytes(activeFile.size_bytes)})
              </div>
            )}
          </div>
          <div className="hotbar" role="toolbar" aria-label="Archive item actions">
            <button
              type="button"
              onClick={() => {
                onEntryChange(null);
              }}
            >
              Back<kbd>Esc</kbd>
            </button>
            <button
              type="button"
              disabled={viewerIndex === 0}
              onClick={() => {
                if (viewerIndex !== null && viewerIndex > 0) {
                  const prev = listing.files[viewerIndex - 1];
                  if (prev) onEntryChange(prev.path);
                }
              }}
            >
              ← Prev
            </button>
            <button
              type="button"
              disabled={viewerIndex === listing.files.length - 1}
              onClick={() => {
                if (viewerIndex !== null && viewerIndex < listing.files.length - 1) {
                  const next = listing.files[viewerIndex + 1];
                  if (next) onEntryChange(next.path);
                }
              }}
            >
              Next →
            </button>
            <span className="muted">
              {activeFile.name} ({formatBytes(activeFile.size_bytes)}) · {String((viewerIndex ?? 0) + 1)} /{" "}
              {String(listing.files.length)}
            </span>
            <span className="spacer" />
            <button type="button" disabled={extracting} onClick={() => void extractOne(activeFile)}>
              Extract this item
            </button>
            <button type="button" disabled={extracting} onClick={() => void extractAll()}>
              Extract all
            </button>
          </div>
        </div>
      ) : listing.folders.length === 0 && listing.files.length === 0 ? (
        <div className="empty">This archive folder is empty.</div>
      ) : (
        <div
          role="grid"
          aria-label={data.name}
          className="scroller zip-grid"
          style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${String(thumbSize)}px, 1fr))` }}
          onClick={(e) => {
            if (e.target === e.currentTarget) setSelectedKey(null);
          }}
        >
          {listing.folders.map((folder) => {
            const key = `zdir:${folder.subpath}`;
            const open = () => {
              navigateSubpath(folder.subpath);
            };
            return (
              <div
                key={key}
                role="gridcell"
                tabIndex={0}
                aria-label={folder.name}
                aria-selected={selectedKey === key}
                className={selectedKey === key ? "tile selected" : "tile"}
                title={`${folder.name} (${formatCount(folder.fileCount)} item${folder.fileCount === 1 ? "" : "s"})`}
                onClick={() => {
                  setSelectedKey(key);
                }}
                onDoubleClick={open}
                onKeyDown={(e) => {
                  if (e.key === "Enter") open();
                }}
              >
                <div className="tile-frame">
                  <div className="folder-glyph" />
                </div>
                <div className="tile-name">{folder.name}</div>
              </div>
            );
          })}
          {listing.files.map((entry) => {
            const key = `zfile:${entry.path}`;
            const open = () => {
              onEntryChange(entry.path);
            };
            return (
              <div
                key={key}
                role="gridcell"
                tabIndex={0}
                aria-label={entry.name}
                aria-selected={selectedKey === key}
                className={selectedKey === key ? "tile selected" : "tile"}
                title={entry.name}
                onClick={() => {
                  setSelectedKey(key);
                }}
                onDoubleClick={open}
                onKeyDown={(e) => {
                  if (e.key === "Enter") open();
                }}
              >
                <div className="tile-frame">
                  {entry.type === "image" ? (
                    <img
                      src={`/api/zip/${String(mediaId)}/entry/thumb?${entryQuery(entry.path)}`}
                      alt=""
                      draggable={false}
                      loading="lazy"
                    />
                  ) : (
                    <div className="placeholder">{entry.ext || entry.type}</div>
                  )}
                </div>
                <div className="tile-name">{entry.name}</div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
