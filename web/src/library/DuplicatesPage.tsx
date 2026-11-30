import { useEffect, useState } from "react";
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
    <div className="duplicates-page" style={{ padding: "20px 24px", overflowY: "auto", height: "100%" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: "0 0 6px 0", fontSize: 22 }}>Duplicates</h1>
          <p className="muted" style={{ margin: 0 }}>
            {String(data.total_groups)} duplicate groups · {formatBytes(data.total_wasted_bytes)} space wasted
          </p>
        </div>
        <button className="primary" onClick={() => { setBulkOpen((o) => !o); }}>
          {bulkOpen ? "Close bulk cleanup" : "Clean up all duplicates…"}
        </button>
      </div>

      {bulkOpen && (
        <div
          className="bulk-panel"
          style={{
            background: "var(--raised)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            padding: 16,
            marginBottom: 24,
          }}
        >
          <h3 style={{ margin: "0 0 8px 0", fontSize: 15 }}>Bulk clean up duplicates</h3>
          <p className="muted" style={{ margin: "0 0 12px 0", fontSize: 13 }}>
            Keep one copy in each group and move the other copies to trash. Tags and importance from trashed copies are merged onto the kept file.
          </p>
          <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
              <span>Keep rule:</span>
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
            {preview && <span style={{ fontSize: 13, color: "var(--text)" }}>{preview}</span>}
          </div>
        </div>
      )}

      <div style={{ display: "grid", gap: 16 }}>
        {data.groups.map((group) => (
          <div
            key={group.content_hash}
            className="duplicate-group"
            style={{
              background: "var(--raised)",
              border: "1px solid var(--border)",
              borderRadius: 8,
              padding: 16,
            }}
          >
            <div style={{ display: "flex", gap: 16, alignItems: "center", marginBottom: 12 }}>
              <img
                src={`/api/media/${String(group.sample_media_id)}/thumb`}
                alt=""
                style={{
                  width: 56,
                  height: 56,
                  objectFit: "cover",
                  borderRadius: 6,
                  background: "var(--bg)",
                }}
              />
              <div style={{ flex: 1 }}>
                <strong style={{ fontSize: 14 }}>{group.copies[0]?.name ?? "Duplicate group"}</strong>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {String(group.copies.length)} copies · {formatBytes(group.size_bytes)} each ·{" "}
                  {formatBytes(group.wasted_bytes)} wasted
                </div>
              </div>
            </div>

            <div style={{ display: "grid", gap: 8 }}>
              {group.copies.map((copy) => {
                const otherIds = group.copies.filter((c) => c.id !== copy.id).map((c) => c.id);
                return (
                  <div
                    key={copy.id}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 12,
                      padding: "8px 12px",
                      background: "var(--surface)",
                      borderRadius: 6,
                      fontSize: 13,
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 8, overflow: "hidden" }}>
                      <span className="chip" style={{ fontSize: 11 }}>
                        {copy.source === "drive" ? "Drive" : "Local"}
                      </span>
                      {copy.important && <span style={{ color: "var(--hl)" }}>★</span>}
                      <button
                        type="button"
                        className="ghost"
                        style={{
                          textAlign: "left",
                          padding: 0,
                          color: "var(--text)",
                          textDecoration: "underline",
                          textUnderlineOffset: 2,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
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
                        <span key={t} className="chip" style={{ fontSize: 11 }}>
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
  );
}
