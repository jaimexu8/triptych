import { useEffect, useState } from "react";
import { getJson, send } from "../api";
import { formatDate } from "./format";
import type { Nav } from "./Chrome";
import type { ProjectSummary } from "./types";

interface Props {
  onNavigate?: (nav: Nav) => void;
  onOpenProject: (projectId: number, projectName?: string) => void;
  onToast: (message: string, undoBatchId?: string) => void;
}

const ASPECT_PRESETS: { label: string; width: number; height: number }[] = [
  { label: "16:9 Widescreen (1920 × 1080)", width: 1920, height: 1080 },
  { label: "4:3 Classic (1440 × 1080)", width: 1440, height: 1080 },
  { label: "1:1 Square (1080 × 1080)", width: 1080, height: 1080 },
  { label: "9:16 Vertical (1080 × 1920)", width: 1080, height: 1920 },
];

export function ProjectsPage({ onOpenProject, onToast }: Props) {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [newModalOpen, setNewModalOpen] = useState(false);
  const [newName, setNewName] = useState("Untitled Project");
  const [presetIndex, setPresetIndex] = useState(0);
  const [renameTarget, setRenameTarget] = useState<ProjectSummary | null>(null);
  const [renameVal, setRenameVal] = useState("");
  const [busy, setBusy] = useState(false);

  const load = () => {
    setLoading(true);
    getJson<ProjectSummary[]>("/api/projects")
      .then((res) => {
        setProjects(res);
        setLoading(false);
      })
      .catch(() => {
        setLoading(false);
      });
  };

  useEffect(() => {
    let cancelled = false;
    getJson<ProjectSummary[]>("/api/projects")
      .then((res) => {
        if (!cancelled) {
          setProjects(res);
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

  const createProject = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!newName.trim() || busy) return;
    setBusy(true);
    try {
      const preset = ASPECT_PRESETS[presetIndex] ?? { label: "16:9", width: 1920, height: 1080 };
      const created = await send<ProjectSummary>("POST", "/api/projects", {
        name: newName.trim(),
        width: preset.width,
        height: preset.height,
      });
      setNewModalOpen(false);
      setNewName("Untitled Project");
      onToast(`Created project "${created.name}"`);
      onOpenProject(created.id, created.name);
    } catch {
      onToast("Failed to create project");
    } finally {
      setBusy(false);
    }
  };

  const duplicateProject = async (p: ProjectSummary) => {
    setBusy(true);
    try {
      const dup = await send<ProjectSummary>("POST", `/api/projects/${String(p.id)}/duplicate`, {});
      onToast(`Duplicated "${dup.name}"`);
      load();
    } catch {
      onToast("Failed to duplicate project");
    } finally {
      setBusy(false);
    }
  };

  const applyRename = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!renameTarget || !renameVal.trim() || busy) return;
    setBusy(true);
    try {
      await send("PATCH", `/api/projects/${String(renameTarget.id)}`, { name: renameVal.trim() });
      onToast(`Renamed project to "${renameVal.trim()}"`);
      setRenameTarget(null);
      load();
    } catch {
      onToast("Failed to rename project");
    } finally {
      setBusy(false);
    }
  };

  const deleteProject = async (p: ProjectSummary) => {
    if (!window.confirm(`Delete project "${p.name}"?`)) return;
    setBusy(true);
    try {
      await send("DELETE", `/api/projects/${String(p.id)}`);
      onToast(`Deleted project "${p.name}"`);
      load();
    } catch {
      onToast("Failed to delete project");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="duplicates-view" style={{ padding: "24px 32px", maxWidth: 1200, margin: "0 auto" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24 }}>
        <div>
          <h1 style={{ margin: "0 0 6px 0", fontSize: 24, fontWeight: 600 }}>Projects</h1>
          <p style={{ margin: 0, color: "var(--color-text-muted)", fontSize: 14 }}>
            Multi-panel slideshows and triptych presentations.
          </p>
        </div>
        <button
          className="btn-primary"
          onClick={() => {
            setNewModalOpen(true);
          }}
          style={{
            padding: "8px 16px",
            background: "var(--color-accent)",
            color: "#fff",
            border: "none",
            borderRadius: 6,
            cursor: "pointer",
            fontWeight: 500,
          }}
        >
          + New Project
        </button>
      </div>

      {loading ? (
        <div style={{ padding: 40, textAlign: "center", color: "var(--color-text-muted)" }}>Loading projects…</div>
      ) : projects.length === 0 ? (
        <div style={{ padding: "64px 24px", textAlign: "center", background: "var(--color-bg-subtle)", borderRadius: 8 }}>
          <h3 style={{ margin: "0 0 8px 0" }}>No projects yet</h3>
          <p style={{ margin: "0 0 20px 0", color: "var(--color-text-muted)" }}>
            Create your first triptych or slideshow project to get started.
          </p>
          <button
            onClick={() => {
              setNewModalOpen(true);
            }}
            style={{
              padding: "8px 16px",
              background: "var(--color-accent)",
              color: "#fff",
              border: "none",
              borderRadius: 6,
              cursor: "pointer",
            }}
          >
            Create Project
          </button>
        </div>
      ) : (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
            gap: 20,
          }}
        >
          {projects.map((p) => {
            const ratio = `${String(p.width)} × ${String(p.height)}`;
            return (
              <div
                key={p.id}
                style={{
                  background: "var(--color-bg-surface, #1e1e24)",
                  border: "1px solid var(--color-border, #333)",
                  borderRadius: 8,
                  overflow: "hidden",
                  display: "flex",
                  flexDirection: "column",
                  transition: "transform 0.15s ease",
                }}
              >
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => {
                    onOpenProject(p.id, p.name);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") onOpenProject(p.id, p.name);
                  }}
                  style={{
                    height: 140,
                    background: p.bg_color || "#000",
                    position: "relative",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                    overflow: "hidden",
                  }}
                >
                  {p.first_thumb_media_id ? (
                    <img
                      src={`/api/media/${String(p.first_thumb_media_id)}/thumb`}
                      alt=""
                      style={{ width: "100%", height: "100%", objectFit: "cover" }}
                    />
                  ) : (
                    <div style={{ color: "#666", fontSize: 13, display: "flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
                      <span style={{ fontSize: 24 }}>🎞</span>
                      <span>Empty project</span>
                    </div>
                  )}
                  <div
                    style={{
                      position: "absolute",
                      bottom: 8,
                      right: 8,
                      background: "rgba(0,0,0,0.7)",
                      color: "#eee",
                      padding: "2px 6px",
                      borderRadius: 4,
                      fontSize: 11,
                    }}
                  >
                    {p.slides_count} slide{p.slides_count === 1 ? "" : "s"}
                  </div>
                </div>

                <div style={{ padding: 14, flex: 1, display: "flex", flexDirection: "column" }}>
                  <div
                    style={{
                      fontWeight: 600,
                      fontSize: 15,
                      marginBottom: 4,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                    title={p.name}
                  >
                    {p.name}
                  </div>
                  <div style={{ fontSize: 12, color: "var(--color-text-muted)", marginBottom: 12 }}>
                    {ratio} · Updated {formatDate(p.updated_at)}
                  </div>
                  <div style={{ display: "flex", gap: 6, marginTop: "auto", borderTop: "1px solid var(--color-border, #333)", paddingTop: 10 }}>
                    <button
                      onClick={() => {
                        onOpenProject(p.id, p.name);
                      }}
                      style={{
                        flex: 1,
                        padding: "6px 10px",
                        background: "var(--color-accent)",
                        color: "#fff",
                        border: "none",
                        borderRadius: 4,
                        fontSize: 13,
                        cursor: "pointer",
                      }}
                    >
                      Open
                    </button>
                    <button
                      onClick={() => void duplicateProject(p)}
                      title="Duplicate project"
                      style={{
                        padding: "6px 10px",
                        background: "transparent",
                        border: "1px solid var(--color-border, #444)",
                        color: "inherit",
                        borderRadius: 4,
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      Copy
                    </button>
                    <button
                      onClick={() => {
                        setRenameTarget(p);
                        setRenameVal(p.name);
                      }}
                      title="Rename project"
                      style={{
                        padding: "6px 10px",
                        background: "transparent",
                        border: "1px solid var(--color-border, #444)",
                        color: "inherit",
                        borderRadius: 4,
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      Rename
                    </button>
                    <button
                      onClick={() => void deleteProject(p)}
                      title="Delete project"
                      style={{
                        padding: "6px 10px",
                        background: "transparent",
                        border: "1px solid #722",
                        color: "#f66",
                        borderRadius: 4,
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      ×
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* New Project Modal */}
      {newModalOpen && (
        <div
          className="modal-backdrop"
          onClick={() => {
            setNewModalOpen(false);
          }}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.6)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
        >
          <div
            className="modal"
            onClick={(e) => {
              e.stopPropagation();
            }}
            style={{
              background: "var(--color-bg-surface, #24242c)",
              padding: 24,
              borderRadius: 8,
              width: 440,
              maxWidth: "90vw",
              border: "1px solid var(--color-border, #444)",
            }}
          >
            <h3 style={{ margin: "0 0 16px 0" }}>New Project</h3>
            <form onSubmit={(e) => void createProject(e)}>
              <div style={{ marginBottom: 14 }}>
                <label htmlFor="project-name" style={{ display: "block", fontSize: 13, marginBottom: 6 }}>
                  Project Name
                </label>
                <input
                  id="project-name"
                  aria-label="Project Name"
                  type="text"
                  value={newName}
                  onChange={(e) => {
                    setNewName(e.target.value);
                  }}
                  autoFocus
                  style={{
                    width: "100%",
                    padding: "8px 10px",
                    background: "var(--color-bg)",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    boxSizing: "border-box",
                  }}
                />
              </div>

              <div style={{ marginBottom: 20 }}>
                <label style={{ display: "block", fontSize: 13, marginBottom: 6 }}>Canvas Aspect Ratio</label>
                <select
                  value={presetIndex}
                  onChange={(e) => {
                    setPresetIndex(Number(e.target.value));
                  }}
                  style={{
                    width: "100%",
                    padding: "8px 10px",
                    background: "var(--color-bg)",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    boxSizing: "border-box",
                  }}
                >
                  {ASPECT_PRESETS.map((ap, i) => (
                    <option key={i} value={i}>
                      {ap.label}
                    </option>
                  ))}
                </select>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button
                  type="button"
                  onClick={() => {
                    setNewModalOpen(false);
                  }}
                  style={{
                    padding: "8px 14px",
                    background: "transparent",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy || !newName.trim()}
                  style={{
                    padding: "8px 16px",
                    background: "var(--color-accent)",
                    color: "#fff",
                    border: "none",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Create
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Rename Modal */}
      {renameTarget && (
        <div
          className="modal-backdrop"
          onClick={() => {
            setRenameTarget(null);
          }}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.6)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
        >
          <div
            className="modal"
            onClick={(e) => {
              e.stopPropagation();
            }}
            style={{
              background: "var(--color-bg-surface, #24242c)",
              padding: 24,
              borderRadius: 8,
              width: 400,
              maxWidth: "90vw",
              border: "1px solid var(--color-border, #444)",
            }}
          >
            <h3 style={{ margin: "0 0 16px 0" }}>Rename Project</h3>
            <form onSubmit={(e) => void applyRename(e)}>
              <div style={{ marginBottom: 20 }}>
                <input
                  type="text"
                  value={renameVal}
                  onChange={(e) => {
                    setRenameVal(e.target.value);
                  }}
                  autoFocus
                  style={{
                    width: "100%",
                    padding: "8px 10px",
                    background: "var(--color-bg)",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    boxSizing: "border-box",
                  }}
                />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button
                  type="button"
                  onClick={() => {
                    setRenameTarget(null);
                  }}
                  style={{
                    padding: "8px 14px",
                    background: "transparent",
                    border: "1px solid var(--color-border, #444)",
                    color: "inherit",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy || !renameVal.trim()}
                  style={{
                    padding: "8px 16px",
                    background: "var(--color-accent)",
                    color: "#fff",
                    border: "none",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Save
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
