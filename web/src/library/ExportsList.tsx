import { useEffect, useState } from "react";
import { getJson } from "../api";
import { formatDate } from "./format";
import type { Nav } from "./Chrome";

export interface ExportEntry {
  id: number;
  project_id: number;
  project_name: string;
  format: string;
  status: "pending" | "running" | "completed" | "failed" | "cancelled";
  progress: number;
  error: string | null;
  created_at: number;
  file_name: string | null;
  destination: "drive" | "local" | null;
  folder_id: number | null;
  media_id: number | null;
}

export function exportStatusText(entry: ExportEntry): string {
  switch (entry.status) {
    case "completed":
      return entry.destination === "drive" ? "Saved to Google Drive" : "Saved on this computer";
    case "running":
      return `Exporting, ${String(Math.round(entry.progress * 100))}%`;
    case "pending":
      return "Waiting to start";
    case "failed":
      return entry.error ? `Failed: ${entry.error}` : "Failed";
    case "cancelled":
      return "Cancelled";
  }
}

export function ExportsList({ onNavigate }: { onNavigate?: ((nav: Nav) => void) | undefined }) {
  const [entries, setEntries] = useState<ExportEntry[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const load = () => {
      getJson<ExportEntry[]>("/api/projects/exports")
        .then((rows) => {
          if (cancelled) return;
          setEntries(rows);
          if (rows.some((r) => r.status === "pending" || r.status === "running")) timer = window.setTimeout(load, 1500);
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
  }, []);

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
      <h2>Exports</h2>
      <ul className="exports-list">
        {entries.map((e) => (
          <li key={e.id} className={`export-row ${e.status}`}>
            <div className="export-main">
              <div className="export-name" title={e.file_name ?? undefined}>
                {e.file_name ?? `${e.project_name}.${e.format}`}
              </div>
              <div className="export-meta">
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
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
