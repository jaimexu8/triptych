import { useCallback, useEffect, useState } from "react";
import { getJson, send } from "../api";
import { formatBytes, formatDate } from "./format";
import { LoadingInline } from "./Loading";

interface TrashItem {
  drive_id: string;
  name: string;
  is_folder: boolean;
  size_bytes: number;
  mtime: number;
}

interface TrashPageData {
  items: TrashItem[];
  next_page_token: string | null;
}

interface Props {
  onToast: (message: string) => void;
}

export function TrashPage({ onToast }: Props) {
  const [items, setItems] = useState<TrashItem[]>([]);
  const [nextToken, setNextToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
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

  const restore = async () => {
    if (selected.size === 0 || busy) return;
    setBusy(true);
    try {
      const res = await send<{ restored: number }>("POST", "/api/trash/drive/restore", {
        drive_ids: [...selected],
      });
      onToast(`Restored ${String(res.restored)} item${res.restored === 1 ? "" : "s"}`);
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
      const res = await send<{ deleted: number }>("POST", "/api/trash/drive/delete", {
        drive_ids: [...selected],
        confirm: confirmText,
      });
      onToast(`Permanently deleted ${String(res.deleted)} item${res.deleted === 1 ? "" : "s"}`);
      setConfirmDelete(false);
      setConfirmText("");
      reload();
    } catch {
      onToast("Couldn't delete forever");
    } finally {
      setBusy(false);
    }
  };

  if (loading && items.length === 0) {
    return (
      <div className="blank" style={{ display: "grid", placeItems: "center" }}>
        <LoadingInline label="Loading Drive trash…" />
      </div>
    );
  }

  return (
    <div className="trash-page" style={{ padding: "20px 24px", overflowY: "auto", height: "100%" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20, gap: 12 }}>
        <div>
          <h1 style={{ margin: "0 0 6px 0", fontSize: 22 }}>Drive trash</h1>
          <p className="muted" style={{ margin: 0 }}>
            Items in Google Drive trash. Restore brings them back; delete forever cannot be undone.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexShrink: 0 }}>
          <button type="button" disabled={selected.size === 0 || busy} onClick={() => void restore()}>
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
            Delete forever…
          </button>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="empty">Drive trash is empty.</div>
      ) : (
        <>
          <table className="list-table" style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr>
                <th style={{ width: 36, textAlign: "left" }}>
                  <input
                    type="checkbox"
                    checked={selected.size === items.length && items.length > 0}
                    onChange={toggleAll}
                    aria-label="Select all"
                  />
                </th>
                <th style={{ textAlign: "left" }}>Name</th>
                <th style={{ textAlign: "left", width: 100 }}>Type</th>
                <th style={{ textAlign: "right", width: 100 }}>Size</th>
                <th style={{ textAlign: "right", width: 140 }}>Modified</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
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
                  <td>{item.name}</td>
                  <td className="muted">{item.is_folder ? "Folder" : "File"}</td>
                  <td style={{ textAlign: "right" }}>{item.is_folder ? "—" : formatBytes(item.size_bytes)}</td>
                  <td style={{ textAlign: "right" }} className="muted">
                    {item.mtime ? formatDate(item.mtime) : "—"}
                  </td>
                </tr>
              ))}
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
              <button type="button" className="ghost" onClick={() => { setConfirmDelete(false); }}>
                ✕
              </button>
            </div>
            <div className="modal-body">
              <p style={{ margin: 0 }}>
                Permanently delete {String(selected.size)} item{selected.size === 1 ? "" : "s"} from Google Drive.
                This cannot be undone.
              </p>
              <label style={{ display: "grid", gap: 6 }}>
                <span>Type DELETE to confirm</span>
                <input
                  type="text"
                  autoFocus
                  value={confirmText}
                  onChange={(e) => {
                    setConfirmText(e.target.value);
                  }}
                />
              </label>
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
