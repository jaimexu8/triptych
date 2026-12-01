import { useEffect, useId, useState, type SyntheticEvent } from "react";
import { getJson, send } from "../api";
import { ConfirmModal } from "./FileModals";
import { formatDate } from "./format";
import { Modal } from "./Modal";
import type { Nav } from "./Chrome";
import type { ProjectSummary } from "./types";

interface Props {
  onNavigate?: (nav: Nav) => void;
  onOpenProject: (projectId: number, projectName?: string) => void;
  onToast: (message: string, undoBatchId?: string) => void;
}

export const CANVAS_PRESETS: readonly { id: string; label: string; width: number; height: number }[] = [
  { id: "16:9", label: "16:9 Widescreen (1920 × 1080)", width: 1920, height: 1080 },
  { id: "4:3", label: "4:3 Classic (1440 × 1080)", width: 1440, height: 1080 },
  { id: "1:1", label: "1:1 Square (1080 × 1080)", width: 1080, height: 1080 },
  { id: "9:16", label: "9:16 Vertical (1080 × 1920)", width: 1080, height: 1920 },
];

export function ProjectsPage({ onOpenProject, onToast }: Props) {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [newModalOpen, setNewModalOpen] = useState(false);
  const [newName, setNewName] = useState("Untitled Project");
  const [presetId, setPresetId] = useState("16:9");
  const [customWidth, setCustomWidth] = useState(1920);
  const [customHeight, setCustomHeight] = useState(1080);
  const [renameTarget, setRenameTarget] = useState<ProjectSummary | null>(null);
  const [renameVal, setRenameVal] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<ProjectSummary | null>(null);
  const [busy, setBusy] = useState(false);

  const nameInputId = useId();
  const aspectSelectId = useId();
  const customWId = useId();
  const customHId = useId();
  const renameInputId = useId();

  const reload = () => {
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

  const openNewModal = () => {
    setNewName("Untitled Project");
    setPresetId("16:9");
    setCustomWidth(1920);
    setCustomHeight(1080);
    setNewModalOpen(true);
  };

  const createProject = async (e: SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!newName.trim() || busy) return;
    setBusy(true);
    try {
      const preset = CANVAS_PRESETS.find((p) => p.id === presetId);
      const width = preset ? preset.width : Math.max(320, Math.min(7680, Math.round(customWidth) || 1920));
      const height = preset ? preset.height : Math.max(320, Math.min(7680, Math.round(customHeight) || 1080));
      const created = await send<ProjectSummary>("POST", "/api/projects", {
        name: newName.trim(),
        width,
        height,
      });
      setNewModalOpen(false);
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
      reload();
    } catch {
      onToast("Failed to duplicate project");
    } finally {
      setBusy(false);
    }
  };

  const applyRename = async (e: SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!renameTarget || !renameVal.trim() || busy) return;
    setBusy(true);
    try {
      await send("PATCH", `/api/projects/${String(renameTarget.id)}`, { name: renameVal.trim() });
      onToast(`Renamed project to "${renameVal.trim()}"`);
      setRenameTarget(null);
      reload();
    } catch {
      onToast("Failed to rename project");
    } finally {
      setBusy(false);
    }
  };

  const confirmDeleteProject = async (p: ProjectSummary) => {
    setBusy(true);
    try {
      await send("DELETE", `/api/projects/${String(p.id)}`);
      onToast(`Deleted project "${p.name}"`);
      reload();
    } catch {
      onToast("Failed to delete project");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="projects-page">
      <div className="projects-page-inner">
        <div className="projects-header">
          <div>
            <h1>Projects</h1>
            <p>Multi-panel slideshows and triptych presentations.</p>
          </div>
          <button type="button" className="primary" onClick={openNewModal}>
            + New Project
          </button>
        </div>

        {loading ? (
          <div className="projects-loading">Loading projects…</div>
        ) : projects.length === 0 ? (
          <div className="projects-empty">
            <h2>No projects yet</h2>
            <p>Create your first triptych or slideshow project to get started.</p>
            <button type="button" className="primary" onClick={openNewModal}>
              Create Project
            </button>
          </div>
        ) : (
          <div className="projects-grid">
            {projects.map((p) => {
              const ratio = `${String(p.width)} × ${String(p.height)}`;
              return (
                <article key={p.id} className="project-card">
                  <button
                    type="button"
                    className="project-card-preview"
                    aria-label={`Open project ${p.name}`}
                    style={p.bg_color ? { background: p.bg_color } : undefined}
                    onClick={() => {
                      onOpenProject(p.id, p.name);
                    }}
                  >
                    {p.first_thumb_media_id ? (
                      <img src={`/api/media/${String(p.first_thumb_media_id)}/thumb`} alt="" />
                    ) : (
                      <span className="project-card-empty">Empty project</span>
                    )}
                    <span className="project-slide-badge">
                      {p.slides_count} slide{p.slides_count === 1 ? "" : "s"}
                    </span>
                  </button>

                  <div className="project-card-body">
                    <div className="project-card-title" title={p.name}>
                      {p.name}
                    </div>
                    <div className="project-card-meta">
                      {ratio} · Updated {formatDate(p.updated_at)}
                    </div>
                    <div className="project-card-actions">
                      <button
                        type="button"
                        className="primary open-btn"
                        onClick={() => {
                          onOpenProject(p.id, p.name);
                        }}
                      >
                        Open
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Duplicate project ${p.name}`}
                        onClick={() => void duplicateProject(p)}
                      >
                        Copy
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Rename project ${p.name}`}
                        onClick={() => {
                          setRenameTarget(p);
                          setRenameVal(p.name);
                        }}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="danger"
                        disabled={busy}
                        aria-label={`Delete project ${p.name}`}
                        title="Delete project"
                        onClick={() => {
                          setDeleteTarget(p);
                        }}
                      >
                        ×
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      {newModalOpen && (
        <Modal
          title="New Project"
          onClose={() => {
            setNewModalOpen(false);
          }}
          onSubmit={(e) => {
            void createProject(e);
          }}
          footer={
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setNewModalOpen(false);
                }}
              >
                Cancel
              </button>
              <button type="submit" className="primary" disabled={busy || !newName.trim()}>
                Create
              </button>
            </>
          }
        >
          <div className="field">
            <label htmlFor={nameInputId}>Project Name</label>
            <input
              id={nameInputId}
              type="text"
              value={newName}
              onChange={(e) => {
                setNewName(e.target.value);
              }}
              autoFocus
            />
          </div>

          <div className="field">
            <label htmlFor={aspectSelectId}>Canvas Size</label>
            <select
              id={aspectSelectId}
              value={presetId}
              onChange={(e) => {
                setPresetId(e.target.value);
              }}
            >
              {CANVAS_PRESETS.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.label}
                </option>
              ))}
              <option value="custom">Custom size…</option>
            </select>
          </div>

          {presetId === "custom" && (
            <div className="field-grid">
              <div className="field">
                <label htmlFor={customWId}>Width (px)</label>
                <input
                  id={customWId}
                  type="number"
                  min={320}
                  max={7680}
                  value={customWidth}
                  onChange={(e) => {
                    setCustomWidth(Number(e.target.value));
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor={customHId}>Height (px)</label>
                <input
                  id={customHId}
                  type="number"
                  min={320}
                  max={7680}
                  value={customHeight}
                  onChange={(e) => {
                    setCustomHeight(Number(e.target.value));
                  }}
                />
              </div>
            </div>
          )}
        </Modal>
      )}

      {renameTarget && (
        <Modal
          title="Rename Project"
          onClose={() => {
            setRenameTarget(null);
          }}
          onSubmit={(e) => {
            void applyRename(e);
          }}
          footer={
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setRenameTarget(null);
                }}
              >
                Cancel
              </button>
              <button type="submit" className="primary" disabled={busy || !renameVal.trim()}>
                Save
              </button>
            </>
          }
        >
          <div className="field">
            <label htmlFor={renameInputId}>Project Name</label>
            <input
              id={renameInputId}
              type="text"
              value={renameVal}
              onChange={(e) => {
                setRenameVal(e.target.value);
              }}
              autoFocus
            />
          </div>
        </Modal>
      )}

      {deleteTarget && (
        <ConfirmModal
          title="Delete project?"
          message={`Delete "${deleteTarget.name}"? Media files in your library are not affected.`}
          confirmLabel="Delete"
          danger
          onConfirm={() => {
            void confirmDeleteProject(deleteTarget);
          }}
          onClose={() => {
            setDeleteTarget(null);
          }}
        />
      )}
    </div>
  );
}
