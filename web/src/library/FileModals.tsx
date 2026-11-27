import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { formatDate } from "./format";
import type { ActionBatch, FolderEntry } from "./types";

export function SingleRenameModal({
  name,
  onClose,
  onRename,
}: {
  name: string;
  onClose: () => void;
  onRename: (newName: string) => Promise<void>;
}) {
  const [val, setVal] = useState(name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!val.trim() || val.trim() === name) return;
    setBusy(true);
    setError(null);
    try {
      await onRename(val.trim());
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Rename failed");
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-dialog" onClick={(e) => { e.stopPropagation(); }}>
        <form onSubmit={(e) => { void submit(e); }}>
          <div className="modal-head">
            <h2>Rename item</h2>
            <button type="button" className="ghost" onClick={onClose}>
              ✕
            </button>
          </div>
          <div className="modal-body">
            <label style={{ display: "grid", gap: 6 }}>
              <span>New name</span>
              <input
                type="text"
                autoFocus
                value={val}
                onChange={(e) => { setVal(e.target.value); }}
                disabled={busy}
              />
            </label>
            {error && <p className="danger" style={{ margin: 0 }}>{error}</p>}
          </div>
          <div className="modal-foot">
            <button type="button" onClick={onClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="primary" disabled={busy || !val.trim() || val.trim() === name}>
              Rename
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

interface RenamePreviewItem {
  media_id: number;
  old_name: string;
  new_name: string;
  valid: boolean;
  error?: string;
}

export function BatchRenameModal({
  mediaIds,
  onClose,
  onApplied,
}: {
  mediaIds: number[];
  onClose: () => void;
  onApplied: (desc: string, batchId: string) => void;
}) {
  const [pattern, setPattern] = useState("file_{n:03}");
  const [start, setStart] = useState(1);
  const [step, setStep] = useState(1);
  const [previews, setPreviews] = useState<RenamePreviewItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(() => {
      if (!pattern.trim()) return;
      void send<{ previews: RenamePreviewItem[] }>("POST", "/api/actions/batch-rename/preview", {
        media_ids: mediaIds,
        pattern: pattern.trim(),
        start_index: start,
        step,
      })
        .then((res) => {
          if (!cancelled) setPreviews(res.previews);
        })
        .catch(() => {
          if (!cancelled) setPreviews([]);
        });
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [mediaIds, pattern, start, step]);

  const hasInvalid = previews.some((p) => !p.valid);

  const apply = async () => {
    if (hasInvalid || previews.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const res = await send<{ batch_id: string; renamed_count: number }>("POST", "/api/actions/batch-rename", {
        media_ids: mediaIds,
        pattern: pattern.trim(),
        start_index: start,
        step,
      });
      onApplied(`Renamed ${String(res.renamed_count)} files`, res.batch_id);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Batch rename failed");
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-dialog wide" onClick={(e) => { e.stopPropagation(); }}>
        <div className="modal-head">
          <h2>Batch rename ({mediaIds.length} items)</h2>
          <button type="button" className="ghost" onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-body">
          <label style={{ display: "grid", gap: 6 }}>
            <span>Pattern</span>
            <input
              type="text"
              autoFocus
              value={pattern}
              onChange={(e) => { setPattern(e.target.value); }}
              placeholder="e.g. vacation_{n:03} or {name}_{date}"
            />
            <small className="muted">
              Tokens: <code>{`{name}`}</code>, <code>{`{n}`}</code>, <code>{`{n:03}`}</code>, <code>{`{date}`}</code>
            </small>
          </label>
          <div style={{ display: "flex", gap: 12 }}>
            <label style={{ display: "grid", gap: 4 }}>
              <span>Start</span>
              <input
                type="number"
                min={0}
                value={start}
                onChange={(e) => { setStart(Number(e.target.value)); }}
                style={{ width: 80 }}
              />
            </label>
            <label style={{ display: "grid", gap: 4 }}>
              <span>Step</span>
              <input
                type="number"
                min={1}
                value={step}
                onChange={(e) => { setStep(Number(e.target.value)); }}
                style={{ width: 80 }}
              />
            </label>
          </div>
          <div>
            <h3 style={{ margin: "10px 0 6px", fontSize: 13, color: "var(--muted)" }}>Preview</h3>
            <div style={{ maxHeight: 220, overflowY: "auto", border: "1px solid var(--border)", borderRadius: "var(--radius)" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                <thead>
                  <tr style={{ background: "var(--bg)", borderBottom: "1px solid var(--border)", textAlign: "left" }}>
                    <th style={{ padding: "6px 8px" }}>Old name</th>
                    <th style={{ padding: "6px 8px" }}>New name</th>
                    <th style={{ padding: "6px 8px" }}>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {previews.map((p) => (
                    <tr key={p.media_id} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td style={{ padding: "6px 8px", color: "var(--text-2)" }}>{p.old_name}</td>
                      <td style={{ padding: "6px 8px", color: p.valid ? "var(--text)" : "var(--danger)" }}>{p.new_name}</td>
                      <td style={{ padding: "6px 8px", color: p.valid ? "var(--success)" : "var(--danger)" }}>
                        {p.valid ? "OK" : (p.error ?? "Invalid")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {error && <p className="danger" style={{ margin: 0 }}>{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => {
              void apply();
            }}
            disabled={busy || hasInvalid || previews.length === 0}
          >
            Apply rename
          </button>
        </div>
      </div>
    </div>
  );
}

export function MoveModal({
  items,
  onClose,
  onMoved,
  onNewFolder,
}: {
  items: { id: number; kind: "media" | "folder" }[];
  onClose: () => void;
  onMoved: (desc: string, batchId: string) => void;
  onNewFolder: () => void;
}) {
  const [folders, setFolders] = useState<FolderEntry[]>([]);
  const [filter, setFilter] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getJson<{ folders: FolderEntry[] }>("/api/folders").then((res) => {
      if (!cancelled) setFolders(res.folders);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const filtered = folders.filter(
    (f) =>
      f.name.toLowerCase().includes(filter.toLowerCase()) ||
      f.rel_path.toLowerCase().includes(filter.toLowerCase()),
  );

  const move = async () => {
    if (selectedId === null) return;
    setBusy(true);
    setError(null);
    try {
      const res = await send<{ batch_id: string; moved_count: number }>("POST", "/api/actions/move", {
        items,
        dest_folder_id: selectedId,
      });
      onMoved(`Moved ${String(res.moved_count)} items`, res.batch_id);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Move failed");
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-dialog" onClick={(e) => { e.stopPropagation(); }}>
        <div className="modal-head">
          <h2>Move ({items.length} items)</h2>
          <button type="button" className="ghost" onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-body">
          <div style={{ display: "flex", gap: 8 }}>
            <input
              type="text"
              autoFocus
              placeholder="Search destination folders…"
              value={filter}
              onChange={(e) => { setFilter(e.target.value); }}
              style={{ flex: 1 }}
            />
            <button
              type="button"
              onClick={() => {
                onClose();
                onNewFolder();
              }}
            >
              + New folder
            </button>
          </div>
          <div style={{ maxHeight: 260, overflowY: "auto", display: "flex", flexDirection: "column", gap: 2 }}>
            {filtered.map((f) => {
              const active = f.id === selectedId;
              return (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => { setSelectedId(f.id); }}
                  style={{
                    textAlign: "left",
                    background: active ? "var(--hl-fill)" : "transparent",
                    borderColor: active ? "var(--hl)" : "transparent",
                    color: active ? "var(--hl)" : "var(--text)",
                    padding: "6px 8px",
                  }}
                >
                  <div style={{ fontWeight: 500 }}>{f.name}</div>
                  <div style={{ fontSize: 11, color: "var(--muted)" }}>{f.rel_path || "/"}</div>
                </button>
              );
            })}
            {filtered.length === 0 && <p className="muted" style={{ padding: 12, textAlign: "center" }}>No folders found</p>}
          </div>
          {error && <p className="danger" style={{ margin: 0 }}>{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => {
              void move();
            }}
            disabled={busy || selectedId === null}
          >
            Move here
          </button>
        </div>
      </div>
    </div>
  );
}

export function NewFolderModal({
  currentFolderId,
  onClose,
  onCreated,
}: {
  currentFolderId: number | null;
  onClose: () => void;
  onCreated: (name: string, batchId: string) => void;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await send<{ batch_id: string; folder_id: number; folder_name: string }>(
        "POST",
        "/api/actions/folders/create",
        {
          parent_folder_id: currentFolderId,
          name: name.trim(),
        },
      );
      onCreated(`Created folder "${res.folder_name}"`, res.batch_id);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create folder");
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-dialog" onClick={(e) => { e.stopPropagation(); }}>
        <form onSubmit={(e) => { void submit(e); }}>
          <div className="modal-head">
            <h2>New folder</h2>
            <button type="button" className="ghost" onClick={onClose}>
              ✕
            </button>
          </div>
          <div className="modal-body">
            <label style={{ display: "grid", gap: 6 }}>
              <span>Folder name</span>
              <input
                type="text"
                autoFocus
                placeholder="Folder name"
                value={name}
                onChange={(e) => { setName(e.target.value); }}
                disabled={busy}
              />
            </label>
            {error && <p className="danger" style={{ margin: 0 }}>{error}</p>}
          </div>
          <div className="modal-foot">
            <button type="button" onClick={onClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="primary" disabled={busy || !name.trim()}>
              Create
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function HistoryModal({
  onClose,
  onUndoTo,
}: {
  onClose: () => void;
  onUndoTo: (batchId: string) => Promise<void>;
}) {
  const [batches, setBatches] = useState<ActionBatch[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void getJson<{ batches: ActionBatch[] }>("/api/actions/history?limit=50").then((res) => {
      if (!cancelled) setBatches(res.batches);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleUndoTo = async (batchId: string) => {
    setBusy(true);
    try {
      await onUndoTo(batchId);
      const res = await getJson<{ batches: ActionBatch[] }>("/api/actions/history?limit=50");
      setBatches(res.batches);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-dialog wide" onClick={(e) => { e.stopPropagation(); }}>
        <div className="modal-head">
          <h2>Action history</h2>
          <button type="button" className="ghost" onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-body">
          {batches.length === 0 ? (
            <p className="muted" style={{ textAlign: "center", padding: 24 }}>
              No recorded actions in this session.
            </p>
          ) : (
            <div style={{ maxHeight: 380, overflowY: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr style={{ background: "var(--bg)", borderBottom: "1px solid var(--border)", textAlign: "left" }}>
                    <th style={{ padding: "6px 8px" }}>Time</th>
                    <th style={{ padding: "6px 8px" }}>Action</th>
                    <th style={{ padding: "6px 8px" }}>Items</th>
                    <th style={{ padding: "6px 8px" }}>Status</th>
                    <th style={{ padding: "6px 8px" }}></th>
                  </tr>
                </thead>
                <tbody>
                  {batches.map((b) => (
                    <tr
                      key={b.batch_id}
                      style={{
                        borderBottom: "1px solid var(--border)",
                        opacity: b.undone ? 0.5 : 1,
                      }}
                    >
                      <td style={{ padding: "6px 8px", color: "var(--muted)", whiteSpace: "nowrap" }}>
                        {formatDate(b.timestamp)}
                      </td>
                      <td style={{ padding: "6px 8px" }}>{b.description}</td>
                      <td style={{ padding: "6px 8px", color: "var(--text-2)" }}>{b.item_count}</td>
                      <td style={{ padding: "6px 8px", color: b.undone ? "var(--warning)" : "var(--success)" }}>
                        {b.undone ? "Undone" : "Applied"}
                      </td>
                      <td style={{ padding: "6px 8px", textAlign: "right" }}>
                        {!b.undone && (
                          <button
                            type="button"
                            onClick={() => {
                              void handleUndoTo(b.batch_id);
                            }}
                            disabled={busy}
                            style={{ fontSize: 11, padding: "2px 6px" }}
                          >
                            Undo to here
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
