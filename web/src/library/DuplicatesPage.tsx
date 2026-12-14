import { useEffect, useState } from "react";
import { Star } from "lucide-react";
import { getJson, send } from "../api";
import { formatBytes, formatDate } from "./format";
import type { Nav } from "./Chrome";
import type { DuplicatesData } from "./types";

interface Props {
  onNavigate: (nav: Nav) => void;
  onResolved: (message: string, batchId?: string) => void;
}

export function DuplicatesPage({ onNavigate, onResolved }: Props) {
  const [data, setData] = useState<DuplicatesData | null>(null);
  const [loading, setLoading] = useState(true);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [rule, setRule] = useState<"oldest" | "newest" | "shortest_path" | "most_tags">("oldest");
  const [preview, setPreview] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = () => {
    setLoading(true);
    getJson<DuplicatesData>("/api/duplicates")
      .then((d) => {
        setData(d);
        setLoading(false);
      })
      .catch(() => {
        setLoading(false);
      });
  };

  useEffect(() => {
    let cancelled = false;
    getJson<DuplicatesData>("/api/duplicates")
      .then((d) => {
        if (!cancelled) {
          setData(d);
          setLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const resolveOne = async (keepId: number, trashIds: number[]) => {
    setBusy(true);
    try {
      const res = await send<{ batch_id: string; status: string }>("POST", "/api/duplicates/resolve", {
        keep_id: keepId,
        trash_ids: trashIds,
      });
      onResolved("Resolved duplicate group", res.batch_id);
      refresh();
    } catch {
      onResolved("Failed to resolve duplicate");
    } finally {
      setBusy(false);
    }
  };

  const previewBulk = async () => {
    try {
      const res = await send<{ trashed_count: number; freed_bytes: number }>(
        "POST",
        "/api/duplicates/resolve-bulk",
        { rule, dry_run: true },
      );
      setPreview(`Will trash ${String(res.trashed_count)} duplicates and free ${formatBytes(res.freed_bytes)}.`);
    } catch {
      setPreview("Could not preview bulk cleanup.");
    }
  };

  const applyBulk = async () => {
    setBusy(true);
    try {
      const res = await send<{ batch_id: string; trashed_count: number; freed_bytes: number }>(
        "POST",
        "/api/duplicates/resolve-bulk",
        { rule, dry_run: false },
      );
      onResolved(`Cleaned up ${String(res.trashed_count)} duplicates (${formatBytes(res.freed_bytes)})`, res.batch_id);
      setBulkOpen(false);
      setPreview(null);
      refresh();
    } catch {
      onResolved("Bulk cleanup failed");
    } finally {
      setBusy(false);
    }
  };

  if (loading && !data) {
    return <div className="blank" />;
  }

  if (!data || data.groups.length === 0) {
    return <div className="empty">No duplicate files found across your library or Google Drive.</div>;
  }

  return (
    <div className="duplicates-page">
      <div className="page-inner">
        <div className="page-header">
          <div>
            <h1>Duplicates</h1>
            <p>
              {String(data.total_groups)} duplicate groups · {formatBytes(data.total_wasted_bytes)} space wasted
            </p>
          </div>
          <button className="primary" onClick={() => { setBulkOpen((o) => !o); }}>
            {bulkOpen ? "Close bulk cleanup" : "Clean up all duplicates"}
          </button>
        </div>

        {bulkOpen && (
          <div className="bulk-panel">
            <h3>Bulk clean up duplicates</h3>
            <p className="muted">
              Keep one copy in each group and move the other copies to trash. Tags and favorites from trashed copies are merged onto the kept file.
            </p>
            <div className="bulk-panel-controls">
              <label className="field-inline">
                <span>Keep rule</span>
                <select
                  aria-label="Keep rule"
                  value={rule}
                  onChange={(e) => {
                    setRule(e.target.value as "oldest" | "newest" | "shortest_path" | "most_tags");
                    setPreview(null);
                  }}
                >
                  <option value="oldest">Oldest file (earliest modified)</option>
                  <option value="newest">Newest file (most recently modified)</option>
                  <option value="shortest_path">Shortest path (top-level copy)</option>
                  <option value="most_tags">Most tags (richest metadata)</option>
                </select>
              </label>
              <button onClick={() => void previewBulk()} disabled={busy}>
                Preview
              </button>
              <button className="danger" onClick={() => void applyBulk()} disabled={busy}>
                {busy ? "Cleaning up…" : "Clean up all"}
              </button>
              {preview && <span style={{ fontSize: 13 }}>{preview}</span>}
            </div>
          </div>
        )}

        <div className="duplicates-list">
          {data.groups.map((group) => (
            <div key={group.content_hash} className="duplicate-group">
              <div className="duplicate-group-head">
                <img
                  src={`/api/media/${String(group.sample_media_id)}/thumb`}
                  alt=""
                  className="duplicate-group-thumb"
                />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="duplicate-group-title">{group.copies[0]?.name ?? "Duplicate group"}</div>
                  <div className="duplicate-group-meta">
                    {String(group.copies.length)} copies · {formatBytes(group.size_bytes)} each ·{" "}
                    {formatBytes(group.wasted_bytes)} wasted
                  </div>
                </div>
              </div>

              <div className="duplicate-copies">
                {group.copies.map((copy) => {
                  const otherIds = group.copies.filter((c) => c.id !== copy.id).map((c) => c.id);
                  return (
                    <div key={copy.id} className="duplicate-copy">
                      <div className="duplicate-copy-info">
                        <span className="chip">{copy.source === "drive" ? "Drive" : "Local"}</span>
                        {copy.important && (
                          <Star size={13} strokeWidth={1.75} fill="currentColor" style={{ color: "var(--hl)", flex: "none" }} aria-hidden="true" />
                        )}
                        <button
                          type="button"
                          className="ghost duplicate-copy-path"
                          title={`Open folder: ${copy.path}`}
                          onClick={() => {
                            if (copy.folder_id !== null) {
                              onNavigate({ view: "folder", folderId: copy.folder_id, flat: false });
                            }
                          }}
                        >
                          {copy.path}
                        </button>
                        <span className="muted" style={{ fontSize: 12, whiteSpace: "nowrap" }}>
                          · {formatDate(copy.mtime)}
                        </span>
                        {copy.tags.map((t) => (
                          <span key={t} className="chip">
                            {t}
                          </span>
                        ))}
                      </div>

                      <button
                        type="button"
                        disabled={busy}
                        style={{ flexShrink: 0 }}
                        onClick={() => void resolveOne(copy.id, otherIds)}
                      >
                        Keep this copy
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
