import { useCallback, useEffect, useState } from "react";
import { File, Film, Folder, Play, X } from "lucide-react";
import { getJson, send } from "../api";
import { formatBytes, formatDate, formatDuration } from "./format";
import { LoadingInline } from "./Loading";
import { BROWSER_IMAGE, BROWSER_VIDEO } from "./media";
import { Modal } from "./Modal";

interface TrashItem {
  drive_id: string;
  name: string;
  is_folder: boolean;
  type?: "folder" | "image" | "video" | "zip" | "pdf" | "other";
  ext?: string;
  mime_type?: string;
  size_bytes: number;
  mtime: number;
  width?: number | null;
  height?: number | null;
  duration_ms?: number | null;
  has_thumb?: boolean;
}

interface TrashPageData {
  items: TrashItem[];
  next_page_token: string | null;
}

interface Props {
  onToast: (message: string) => void;
}

function trashThumbUrl(driveId: string): string {
  return `/api/trash/drive/${encodeURIComponent(driveId)}/thumb`;
}

function trashFileUrl(driveId: string): string {
  return `/api/trash/drive/${encodeURIComponent(driveId)}/file`;
}

function canPreview(item: TrashItem): boolean {
  if (item.is_folder) return false;
  if (item.type === "image" || item.type === "video") return true;
  return Boolean(item.has_thumb);
}

function TrashThumb({
  item,
  failed,
  onFail,
  size = "grid",
}: {
  item: TrashItem;
  failed: boolean;
  onFail: () => void;
  size?: "grid" | "list";
}) {
  if (!item.is_folder && item.has_thumb && !failed) {
    return <img src={trashThumbUrl(item.drive_id)} alt="" loading="lazy" draggable={false} onError={onFail} />;
  }
  const iconSize = size === "grid" ? 28 : 16;
  if (item.is_folder) return <Folder size={iconSize} strokeWidth={1.5} className="icon" aria-hidden="true" />;
  if (item.type === "video") return <Film size={iconSize} strokeWidth={1.5} className="icon" aria-hidden="true" />;
  return <File size={iconSize} strokeWidth={1.5} className="icon" aria-hidden="true" />;
}

export function TrashPage({ onToast }: Props) {
  const [items, setItems] = useState<TrashItem[]>([]);
  const [nextToken, setNextToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [failedThumbs, setFailedThumbs] = useState<Set<string>>(new Set());
  const [previewItem, setPreviewItem] = useState<TrashItem | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmText, setConfirmText] = useState("");

  useEffect(() => {
    let cancelled = false;
    getJson<TrashPageData>("/api/trash/drive", { page_token: null })
      .then((data) => {
        if (cancelled) return;
        setItems(data.items);
        setNextToken(data.next_page_token);
        setSelected(new Set());
        setFailedThumbs(new Set());
        setLoading(false);
      })
      .catch(() => {
        if (cancelled) return;
        setItems([]);
        setNextToken(null);
        setLoading(false);
        onToast("Couldn't load Drive trash");
      });
    return () => {
      cancelled = true;
    };
  }, [onToast]);

  const reload = useCallback(() => {
    setLoading(true);
    getJson<TrashPageData>("/api/trash/drive", { page_token: null })
      .then((data) => {
        setItems(data.items);
        setNextToken(data.next_page_token);
        setSelected(new Set());
        setFailedThumbs(new Set());
        setLoading(false);
      })
      .catch(() => {
        setItems([]);
        setNextToken(null);
        setLoading(false);
        onToast("Couldn't load Drive trash");
      });
  }, [onToast]);

  const loadMore = () => {
    if (!nextToken || loadingMore) return;
    setLoadingMore(true);
    getJson<TrashPageData>("/api/trash/drive", { page_token: nextToken })
      .then((data) => {
        setItems((prev) => [...prev, ...data.items]);
        setNextToken(data.next_page_token);
        setLoadingMore(false);
      })
      .catch(() => {
        setLoadingMore(false);
        onToast("Couldn't load Drive trash");
      });
  };

  const markThumbFailed = (driveId: string) => {
    setFailedThumbs((prev) => {
      if (prev.has(driveId)) return prev;
      const next = new Set(prev);
      next.add(driveId);
      return next;
    });
  };

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAll = () => {
    setSelected((prev) => (prev.size === items.length ? new Set() : new Set(items.map((i) => i.drive_id))));
  };

  const restoreIds = async (ids: string[]) => {
    if (ids.length === 0 || busy) return;
    setBusy(true);
    try {
      const res = await send<{ restored: number }>("POST", "/api/trash/drive/restore", {
        drive_ids: ids,
      });
      onToast(`Restored ${String(res.restored)} item${res.restored === 1 ? "" : "s"}`);
      setPreviewItem((cur) => (cur && ids.includes(cur.drive_id) ? null : cur));
      reload();
    } catch {
      onToast("Couldn't restore from trash");
    } finally {
      setBusy(false);
    }
  };

  const deleteForever = async () => {
    if (selected.size === 0 || busy || confirmText !== "DELETE") return;
    setBusy(true);
    try {
      const ids = [...selected];
      const res = await send<{ deleted: number }>("POST", "/api/trash/drive/delete", {
        drive_ids: ids,
        confirm: confirmText,
      });
      onToast(`Permanently deleted ${String(res.deleted)} item${res.deleted === 1 ? "" : "s"}`);
      setConfirmDelete(false);
      setConfirmText("");
      setPreviewItem((cur) => (cur && ids.includes(cur.drive_id) ? null : cur));
      reload();
    } catch {
      onToast("Couldn't delete forever");
    } finally {
      setBusy(false);
    }
  };

  const openPreview = (item: TrashItem) => {
    if (!canPreview(item)) return;
    setPreviewFailed(false);
    setPreviewItem(item);
  };

  if (loading && items.length === 0) {
    return (
      <div className="blank" style={{ display: "grid", placeItems: "center" }}>
        <LoadingInline label="Loading Drive trash…" />
      </div>
    );
  }

  return (
    <div className="trash-page">
      <div className="page-inner">
        <div className="page-header">
          <div>
            <h1>Drive trash</h1>
            <p>Items in Google Drive trash. Restore brings them back; delete forever cannot be undone.</p>
          </div>
          <div className="page-header-actions">
            {items.length > 0 && (
              <>
                <button type="button" onClick={toggleAll}>
                  {selected.size === items.length ? "Clear selection" : "Select all"}
                </button>
                <div className="segmented" role="group" aria-label="Layout">
                  {(["grid", "list"] as const).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      aria-pressed={viewMode === mode}
                      onClick={() => {
                        setViewMode(mode);
                      }}
                    >
                      {mode === "grid" ? "Grid" : "List"}
                    </button>
                  ))}
                </div>
              </>
            )}
            <button type="button" disabled={selected.size === 0 || busy} onClick={() => void restoreIds([...selected])}>
              Restore
            </button>
            <button
              type="button"
              className="danger"
              disabled={selected.size === 0 || busy}
              onClick={() => {
                setConfirmDelete(true);
                setConfirmText("");
              }}
            >
              Delete forever
            </button>
          </div>
        </div>

        {items.length === 0 ? (
          <div className="projects-empty">
            <p style={{ margin: 0 }}>Drive trash is empty</p>
          </div>
        ) : viewMode === "grid" ? (
          <>
            <div className="trash-grid">
              {items.map((item) => {
                const isSelected = selected.has(item.drive_id);
                const previewable = canPreview(item);
                return (
                  <article key={item.drive_id} className={isSelected ? "trash-card selected" : "trash-card"}>
                    <div className="trash-card-stage">
                      <button
                        type="button"
                        className="trash-card-preview"
                        aria-label={previewable ? `Preview ${item.name}` : item.name}
                        onClick={() => {
                          if (previewable) openPreview(item);
                          else toggle(item.drive_id);
                        }}
                      >
                        <TrashThumb
                          item={item}
                          failed={failedThumbs.has(item.drive_id)}
                          onFail={() => {
                            markThumbFailed(item.drive_id);
                          }}
                        />
                        {item.type === "video" && (
                          <span className="trash-video-badge" aria-hidden="true">
                            <Play size={11} strokeWidth={1.75} fill="currentColor" />
                            {item.duration_ms ? <span>{formatDuration(item.duration_ms)}</span> : null}
                          </span>
                        )}
                      </button>
                      <label className="trash-card-check" aria-label={`Select ${item.name}`}>
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => {
                            toggle(item.drive_id);
                          }}
                        />
                      </label>
                    </div>
                    <div className="trash-card-meta">
                      <div className="trash-card-name" title={item.name}>
                        {item.name}
                      </div>
                      <div className="trash-card-sub">
                        <span>{item.is_folder ? "Folder" : formatBytes(item.size_bytes)}</span>
                        {item.mtime ? <span> · {formatDate(item.mtime)}</span> : null}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
            {nextToken && (
              <div style={{ marginTop: 16 }}>
                <button type="button" disabled={loadingMore} onClick={loadMore}>
                  {loadingMore ? "Loading…" : "Load more"}
                </button>
              </div>
            )}
          </>
        ) : (
          <>
            <table className="list-table">
              <thead>
                <tr>
                  <th style={{ width: 40 }}>
                    <input
                      type="checkbox"
                      checked={selected.size === items.length && items.length > 0}
                      onChange={toggleAll}
                      aria-label="Select all"
                    />
                  </th>
                  <th>Name</th>
                  <th style={{ width: 100 }}>Type</th>
                  <th className="num" style={{ width: 104 }}>Size</th>
                  <th className="num" style={{ width: 156 }}>Modified</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const previewable = canPreview(item);
                  return (
                    <tr key={item.drive_id}>
                      <td>
                        <input
                          type="checkbox"
                          checked={selected.has(item.drive_id)}
                          onChange={() => {
                            toggle(item.drive_id);
                          }}
                          aria-label={`Select ${item.name}`}
                        />
                      </td>
                      <td>
                        <div className="trash-list-name">
                          <button
                            type="button"
                            className="trash-list-thumb"
                            aria-label={previewable ? `Preview ${item.name}` : item.name}
                            disabled={!previewable}
                            onClick={() => {
                              openPreview(item);
                            }}
                          >
                            <TrashThumb
                              item={item}
                              failed={failedThumbs.has(item.drive_id)}
                              onFail={() => {
                                markThumbFailed(item.drive_id);
                              }}
                              size="list"
                            />
                          </button>
                          {previewable ? (
                            <button
                              type="button"
                              className="ghost trash-name-btn"
                              onClick={() => {
                                openPreview(item);
                              }}
                            >
                              {item.name}
                            </button>
                          ) : (
                            <span>{item.name}</span>
                          )}
                        </div>
                      </td>
                      <td className="muted">{item.is_folder ? "Folder" : item.ext ? `${item.type ?? "file"} · ${item.ext}` : "File"}</td>
                      <td className="num">{item.is_folder ? "-" : formatBytes(item.size_bytes)}</td>
                      <td className="num muted">{item.mtime ? formatDate(item.mtime) : "-"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {nextToken && (
              <div style={{ marginTop: 16 }}>
                <button type="button" disabled={loadingMore} onClick={loadMore}>
                  {loadingMore ? "Loading…" : "Load more"}
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {previewItem && (
        <Modal
          title={previewItem.name}
          fill
          onClose={() => {
            setPreviewItem(null);
          }}
          footer={
            <>
              <span className="muted" style={{ marginRight: "auto", fontSize: 12 }}>
                {formatBytes(previewItem.size_bytes)}
                {previewItem.width && previewItem.height ? ` · ${String(previewItem.width)} × ${String(previewItem.height)}` : ""}
                {previewItem.mtime ? ` · ${formatDate(previewItem.mtime)}` : ""}
              </span>
              <button
                type="button"
                disabled={busy}
                onClick={() => void restoreIds([previewItem.drive_id])}
              >
                Restore
              </button>
              <button
                type="button"
                className="danger"
                disabled={busy}
                onClick={() => {
                  setSelected(new Set([previewItem.drive_id]));
                  setConfirmDelete(true);
                  setConfirmText("");
                }}
              >
                Delete forever
              </button>
            </>
          }
        >
          <div className="media-preview">
            {previewFailed ? (
              <p className="muted">Preview is not available for this file</p>
            ) : previewItem.type === "video" && previewItem.ext && BROWSER_VIDEO.has(previewItem.ext) ? (
              <video
                src={trashFileUrl(previewItem.drive_id)}
                poster={previewItem.has_thumb ? trashThumbUrl(previewItem.drive_id) : undefined}
                controls
                autoPlay
                playsInline
                onError={() => {
                  setPreviewFailed(true);
                }}
              />
            ) : previewItem.type === "image" && previewItem.ext && BROWSER_IMAGE.has(previewItem.ext) ? (
              <img
                src={trashFileUrl(previewItem.drive_id)}
                alt={previewItem.name}
                onError={() => {
                  setPreviewFailed(true);
                }}
              />
            ) : previewItem.has_thumb ? (
              <img
                src={trashThumbUrl(previewItem.drive_id)}
                alt={previewItem.name}
                onError={() => {
                  setPreviewFailed(true);
                }}
              />
            ) : (
              <p className="muted">Preview is not available for this file</p>
            )}
          </div>
        </Modal>
      )}

      {confirmDelete && (
        <div className="modal-backdrop" onClick={() => { setConfirmDelete(false); }}>
          <div
            className="modal-dialog"
            role="alertdialog"
            aria-labelledby="delete-forever-title"
            onClick={(e) => {
              e.stopPropagation();
            }}
          >
            <div className="modal-head">
              <h2 id="delete-forever-title">Delete forever?</h2>
              <button type="button" className="ghost icon-btn" aria-label="Close" onClick={() => { setConfirmDelete(false); }}>
                <X size={16} strokeWidth={1.5} aria-hidden="true" />
              </button>
            </div>
            <div className="modal-body">
              <p style={{ margin: 0 }}>
                Permanently delete {String(selected.size)} item{selected.size === 1 ? "" : "s"} from Google Drive.
                This cannot be undone.
              </p>
              <div className="field">
                <label htmlFor="delete-confirm-input">Type DELETE to confirm</label>
                <input
                  id="delete-confirm-input"
                  type="text"
                  autoFocus
                  value={confirmText}
                  onChange={(e) => {
                    setConfirmText(e.target.value);
                  }}
                />
              </div>
            </div>
            <div className="modal-foot">
              <button type="button" className="ghost" onClick={() => { setConfirmDelete(false); }}>
                Cancel
              </button>
              <button
                type="button"
                className="danger"
                disabled={busy || confirmText !== "DELETE"}
                onClick={() => void deleteForever()}
              >
                Delete forever
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
