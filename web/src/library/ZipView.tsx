import { useCallback, useEffect, useMemo, useState } from "react";
import { getJson, send } from "../api";
import { formatBytes, formatCount } from "./format";
import type { Crumb } from "./types";
import { listZipSubpath, type ZipEntry } from "./zipTree";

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

  if (loading) return <div className="empty">Opening zip archive…</div>;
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
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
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
          style={{
            flex: 1,
            overflow: "auto",
            padding: 16,
            display: "grid",
            gridTemplateColumns: `repeat(auto-fill, minmax(${String(Math.max(120, thumbSize))}px, 1fr))`,
            gap: 12,
            alignContent: "start",
          }}
        >
          {listing.folders.map((folder) => (
            <button
              key={`zdir:${folder.subpath}`}
              type="button"
              role="gridcell"
              className="tile"
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                padding: 12,
                gap: 6,
                minHeight: Math.max(120, thumbSize),
                textAlign: "center",
              }}
              onDoubleClick={() => {
                navigateSubpath(folder.subpath);
              }}
              onClick={() => {
                navigateSubpath(folder.subpath);
              }}
            >
              <div className="folder-glyph" aria-hidden="true" style={{ width: 64, height: 48 }} />
              <span className="tile-name" style={{ wordBreak: "break-word" }}>
                {folder.name}
              </span>
              <span className="muted" style={{ fontSize: 11 }}>
                {formatCount(folder.fileCount)} item{folder.fileCount === 1 ? "" : "s"}
              </span>
            </button>
          ))}
          {listing.files.map((entry) => (
            <button
              key={`zfile:${entry.path}`}
              type="button"
              role="gridcell"
              className="tile"
              style={{
                display: "flex",
                flexDirection: "column",
                padding: 6,
                gap: 6,
                minHeight: Math.max(120, thumbSize),
                textAlign: "left",
              }}
              onClick={() => {
                onEntryChange(entry.path);
              }}
              onDoubleClick={() => {
                onEntryChange(entry.path);
              }}
            >
              <div
                style={{
                  flex: 1,
                  width: "100%",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  overflow: "hidden",
                  borderRadius: 6,
                  background: "var(--surface)",
                  minHeight: Math.max(84, thumbSize - 44),
                }}
              >
                {entry.type === "image" ? (
                  <img
                    src={`/api/zip/${String(mediaId)}/entry/thumb?${entryQuery(entry.path)}`}
                    alt={entry.name}
                    loading="lazy"
                    style={{ width: "100%", height: "100%", objectFit: "cover" }}
                  />
                ) : (
                  <span className="muted" style={{ textTransform: "uppercase", fontSize: 12 }}>
                    {entry.ext || entry.type}
                  </span>
                )}
              </div>
              <span
                className="tile-name"
                style={{
                  fontSize: 12,
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  width: "100%",
                }}
                title={entry.path}
              >
                {entry.name}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
