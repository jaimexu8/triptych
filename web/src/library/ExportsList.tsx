import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { formatDate } from "./format";
import type { Nav } from "./Chrome";

export interface ExportEntry {
  id: number;
  project_id: number;
  project_name: string;
  format: string;
  status: "pending" | "running" | "completed" | "failed" | "cancelled";
  stage?: "preparing" | "encoding" | "uploading" | null;
  progress: number;
  error: string | null;
  created_at: number;
  file_name: string | null;
  destination: "drive" | "local" | null;
  folder_id: number | null;
  media_id: number | null;
}

const STAGES: Record<NonNullable<ExportEntry["stage"]>, string> = {
  preparing: "Preparing media",
  encoding: "Exporting",
  uploading: "Uploading to Drive",
};

export function exportStatusText(entry: ExportEntry): string {
  switch (entry.status) {
    case "completed":
      return entry.destination === "drive" ? "Saved to Google Drive" : "Saved on this computer";
    case "running":
      return `${entry.stage ? STAGES[entry.stage] : "Exporting"}, ${String(Math.round(entry.progress * 100))}%`;
    case "pending":
      return "Waiting to start";
    case "failed":
      return entry.error ? `Failed: ${entry.error}` : "Failed";
    case "cancelled":
      return "Cancelled";
  }
}

export function isActive(entry: Pick<ExportEntry, "status">): boolean {
  return entry.status === "pending" || entry.status === "running";
}

interface Props {
  onNavigate?: ((nav: Nav) => void) | undefined;
  onToast?: (message: string) => void;
}

export function ExportsList({ onNavigate, onToast }: Props) {
  const [entries, setEntries] = useState<ExportEntry[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [busyId, setBusyId] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const load = () => {
      getJson<ExportEntry[]>("/api/projects/exports")
        .then((rows) => {
          if (cancelled) return;
          setEntries(rows);
          if (rows.some(isActive)) timer = window.setTimeout(load, 1500);
        })
        .catch(() => {
          if (!cancelled) setEntries([]);
        });
    };
    load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [revision]);

  const act = async (entry: ExportEntry, action: "cancel" | "dismiss") => {
    setBusyId(entry.id);
    try {
      if (action === "cancel") await send("DELETE", `/api/projects/exports/${String(entry.id)}`);
      else await send("POST", `/api/projects/exports/${String(entry.id)}/dismiss`);
      setEntries((prev) => (action === "dismiss" && prev ? prev.filter((e) => e.id !== entry.id) : prev));
    } catch {
      onToast?.(action === "cancel" ? "Couldn't cancel the export" : "Couldn't dismiss the export");
    } finally {
      setBusyId(null);
      setRevision((r) => r + 1);
    }
  };

  const finished = entries?.filter((e) => !isActive(e)) ?? [];

  if (!entries || entries.length === 0) {
    return (
      <section className="exports-section" aria-label="Exports">
        <h2>Exports</h2>
        <p className="muted">{entries ? "Nothing exported yet. Exports you make from a project are listed here." : ""}</p>
      </section>
    );
  }

  return (
    <section className="exports-section" aria-label="Exports">
      <div className="exports-head">
        <h2>Exports</h2>
        {finished.length > 1 && (
          <button
            type="button"
            className="ghost"
            onClick={() => {
              void Promise.all(finished.map((e) => send("POST", `/api/projects/exports/${String(e.id)}/dismiss`)))
                .catch(() => onToast?.("Couldn't dismiss every export"))
                .finally(() => {
                  setRevision((r) => r + 1);
                });
            }}
          >
            Dismiss all finished
          </button>
        )}
      </div>
      {entries.some((e) => e.status === "failed") && (
        <p className="muted exports-note">Failure details are saved to the Triptych Logs folder in Google Drive.</p>
      )}
      <ul className="exports-list">
        {entries.map((e) => (
          <li key={e.id} className={`export-row ${e.status}`}>
            <div className="export-main">
              <div className="export-name" title={e.file_name ?? undefined}>
                {e.file_name ?? `${e.project_name}.${e.format}`}
              </div>
              <div className="export-meta" title={e.error ?? undefined}>
                {e.project_name} · {e.format.toUpperCase()} · {formatDate(e.created_at * 1000)} · {exportStatusText(e)}
              </div>
            </div>
            <div className="export-actions">
              {e.status === "completed" && e.folder_id !== null && onNavigate && (
                <button
                  type="button"
                  onClick={() => {
                    if (e.folder_id !== null) onNavigate({ view: "folder", folderId: e.folder_id, flat: false });
                  }}
                >
                  Show in library
                </button>
              )}
              {e.status === "completed" && (
                <a className="button" href={`/api/projects/exports/${String(e.id)}/download`} download>
                  Download
                </a>
              )}
              {isActive(e) ? (
                <button type="button" disabled={busyId === e.id} onClick={() => void act(e, "cancel")}>
                  Cancel
                </button>
              ) : (
                <button
                  type="button"
                  className="ghost"
                  disabled={busyId === e.id}
                  aria-label={`Dismiss ${e.file_name ?? e.project_name}`}
                  title="Remove from this list"
                  onClick={() => void act(e, "dismiss")}
                >
                  Dismiss
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
