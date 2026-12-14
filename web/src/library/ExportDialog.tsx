import { useEffect, useId, useRef, useState } from "react";
import { ApiError, getJson, send } from "../api";
import { Modal } from "./Modal";
import type { DriveStatus, ExportFormatsInfo, ExportJob, Project, Settings } from "./types";

const STAGE_LABELS: Record<NonNullable<ExportJob["stage"]>, string> = {
  preparing: "Preparing media",
  encoding: "Encoding",
  uploading: "Uploading to Drive",
};

interface Props {
  project: Project;
  activeSlideIndex: number;
  onClose: () => void;
  onToast: (msg: string) => void;
}

interface FormatOption {
  id: string;
  label: string;
  description: string;
}

function buildFormatOptions(info: ExportFormatsInfo | null): FormatOption[] {
  const all = candidateFormats(info);
  const available = new Set(info?.available.flatMap((id) => (id === "image" ? ["png", "jpeg"] : [id])));
  const offered = info ? all.filter((o) => available.has(o.id)) : all;
  return offered.length > 0 ? offered : all;
}

function candidateFormats(info: ExportFormatsInfo | null): FormatOption[] {
  if (info?.has_video) {
    return [
      { id: "mp4", label: "MP4 Video (H.264 + AAC)", description: "Suggested for projects with video" },
      { id: "webm", label: "WebM Video (VP9 + Opus)", description: "Open web video format" },
      { id: "zip_posters", label: "ZIP of Poster Frames", description: "One still image per slide" },
    ];
  }
  if (info && info.total_slides > 1) {
    return [
      { id: "pdf", label: "PDF Document", description: "Suggested (1 page per slide)" },
      { id: "mp4", label: "MP4 Slideshow", description: "Video with slide timings" },
      { id: "zip_images", label: "ZIP of Slide Images", description: "PNG or JPEG per slide" },
    ];
  }
  return [
    { id: "png", label: "Single Image (PNG)", description: "Suggested lossless image" },
    { id: "jpeg", label: "Single Image (JPEG)", description: "Compact image" },
    { id: "pdf", label: "PDF Document", description: "1 page matching canvas ratio" },
  ];
}

function describeOutput(job: ExportJob, driveFolder: string): string | null {
  if (!job.output_path) return null;
  if (job.output_path.startsWith("drive:")) {
    const rest = job.output_path.slice("drive:".length);
    const slash = rest.indexOf("/");
    const filename = slash >= 0 ? rest.slice(slash + 1) : rest;
    return `Saved to Google Drive: ${driveFolder}/${filename}`;
  }
  return `Saved to ${job.output_path}`;
}

async function readErrorDetail(err: unknown): Promise<string> {
  if (err instanceof ApiError) {
    try {
      const body = (await err.response.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) return body.detail;
    } catch {
      return "Failed to start export";
    }
  }
  return "Failed to start export";
}

export function ExportDialog({ project, activeSlideIndex, onClose, onToast }: Props) {
  const [formatsInfo, setFormatsInfo] = useState<ExportFormatsInfo | null>(null);
  const [driveConnected, setDriveConnected] = useState(false);
  const [loading, setLoading] = useState(true);

  const [selectedFormat, setSelectedFormat] = useState<string>("png");
  const [resolution, setResolution] = useState<string>("canvas");
  const [quality, setQuality] = useState<number>(90);
  const [videoQuality, setVideoQuality] = useState<string>("high");
  const [fps, setFps] = useState<number>(30);
  const [crossfade, setCrossfade] = useState<boolean>(project.crossfade > 0);
  const [slideOption, setSlideOption] = useState<"current" | "first">("current");
  const [zipImageFormat, setZipImageFormat] = useState<"png" | "jpeg">("png");

  const [destination, setDestination] = useState<"drive" | "local">("local");
  const [driveFolder, setDriveFolder] = useState<string>("Triptych Exports");
  const [localDir, setLocalDir] = useState<string>("");

  const [activeJob, setActiveJob] = useState<ExportJob | null>(null);
  const [exporting, setExporting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const idPrefix = useId();

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      getJson<ExportFormatsInfo>(`/api/projects/${String(project.id)}/export/formats`),
      getJson<DriveStatus>("/api/drive").catch(() => null),
      getJson<Settings>("/api/settings").catch(() => null),
    ])
      .then(([info, drive, settings]) => {
        if (cancelled) return;
        setFormatsInfo(info);
        setSelectedFormat(info.suggested === "image" ? "png" : info.suggested);

        const connected = Boolean(drive?.connected);
        setDriveConnected(connected);
        setDestination(connected ? "drive" : "local");
        if (settings?.drive_export_folder) {
          setDriveFolder(settings.drive_export_folder);
        }
        if (settings?.local_export_dir) {
          setLocalDir(settings.local_export_dir);
        }
        setLoading(false);
      })
      .catch(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [project.id]);

  const pollJobStatus = (jobId: number) => {
    getJson<ExportJob>(`/api/projects/exports/${String(jobId)}`)
      .then((job) => {
        setActiveJob(job);
        if (job.status === "completed") {
          setExporting(false);
          onToast("Export completed");
        } else if (job.status === "failed") {
          setExporting(false);
          onToast(`Export failed: ${job.error ?? "Unknown error"}`);
        } else if (job.status === "cancelled") {
          setExporting(false);
          onToast("Export cancelled");
        } else {
          pollTimerRef.current = window.setTimeout(() => {
            pollJobStatus(jobId);
          }, 500);
        }
      })
      .catch(() => {
        setExporting(false);
      });
  };

  useEffect(() => {
    return () => {
      if (pollTimerRef.current !== null) {
        clearTimeout(pollTimerRef.current);
      }
    };
  }, []);

  const handleStartExport = async () => {
    setExporting(true);
    setActiveJob(null);
    setErrorMsg(null);

    const targetSlideIdx = slideOption === "current" ? activeSlideIndex : 0;
    const settings: Record<string, unknown> = {
      destination,
      slide_index: targetSlideIdx,
      quality,
      resolution,
      fps,
      quality_preset: videoQuality,
      crossfade,
      image_format: selectedFormat === "zip_images" || selectedFormat === "zip_posters" ? zipImageFormat : undefined,
    };

    if (destination === "drive") {
      settings.drive_folder = driveFolder.trim() || "Triptych Exports";
    } else if (localDir.trim()) {
      settings.output_dir = localDir.trim();
    }

    try {
      const job = await send<ExportJob>("POST", `/api/projects/${String(project.id)}/export`, {
        format: selectedFormat,
        settings,
      });
      setActiveJob(job);
      pollJobStatus(job.id);
    } catch (err) {
      const detail = await readErrorDetail(err);
      setExporting(false);
      setErrorMsg(detail);
      onToast(detail);
    }
  };

  const handleCancelExport = async () => {
    if (!activeJob) return;
    try {
      const cancelled = await send<ExportJob>("DELETE", `/api/projects/exports/${String(activeJob.id)}`);
      onToast("Export cancelled");
      if (pollTimerRef.current !== null) {
        clearTimeout(pollTimerRef.current);
      }
      setExporting(false);
      setActiveJob(cancelled);
    } catch {
      onToast("Failed to cancel export");
    }
  };

  const formatOptions = buildFormatOptions(formatsInfo);
  const isVideoFormat = selectedFormat === "mp4" || selectedFormat === "webm";
  const isImageFormat = selectedFormat === "png" || selectedFormat === "jpeg" || selectedFormat === "image";
  const isZipFormat = selectedFormat === "zip_images" || selectedFormat === "zip_posters";
  const showQualitySlider =
    selectedFormat === "jpeg" || selectedFormat === "pdf" || (isZipFormat && zipImageFormat === "jpeg");

  const outputSummary = activeJob?.status === "completed" ? describeOutput(activeJob, driveFolder) : null;

  return (
    <Modal
      title="Export Project"
      wide
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose}>
            {activeJob?.status === "completed" ? "Done" : "Cancel"}
          </button>
          {exporting && activeJob && (activeJob.status === "pending" || activeJob.status === "running") ? (
            <button
              type="button"
              className="primary danger"
              onClick={() => {
                void handleCancelExport();
              }}
            >
              Cancel export
            </button>
          ) : (
            <button
              type="button"
              className="primary btn-start-export"
              disabled={loading || exporting}
              onClick={() => {
                void handleStartExport();
              }}
            >
              {exporting ? "Exporting…" : "Export"}
            </button>
          )}
        </>
      }
    >
      {loading ? (
        <div className="export-loading">Analyzing project contents…</div>
      ) : (
        <div className="export-dialog-body">
          <div className="export-section">
            <span className="field-group-title">Format</span>
            <div className="export-format-grid">
              {formatOptions.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={selectedFormat === opt.id ? "export-format-card selected" : "export-format-card"}
                  aria-pressed={selectedFormat === opt.id}
                  onClick={() => {
                    setSelectedFormat(opt.id);
                  }}
                >
                  <span className="export-format-title">{opt.label}</span>
                  <span className="export-format-desc">{opt.description}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="export-section">
            <span className="field-group-title">Export settings</span>

            {isVideoFormat && (
              <div className="export-settings-grid">
                <div className="field">
                  <label htmlFor={`${idPrefix}-res`}>Resolution</label>
                  <select
                    id={`${idPrefix}-res`}
                    value={resolution}
                    onChange={(e) => {
                      setResolution(e.target.value);
                    }}
                  >
                    <option value="canvas">
                      Canvas Size ({project.width}×{project.height})
                    </option>
                    <option value="720p">720p (HD)</option>
                    <option value="1080p">1080p (Full HD)</option>
                    <option value="4k">4K (Ultra HD)</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor={`${idPrefix}-vqual`}>Quality</label>
                  <select
                    id={`${idPrefix}-vqual`}
                    value={videoQuality}
                    onChange={(e) => {
                      setVideoQuality(e.target.value);
                    }}
                  >
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Fast / Low</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor={`${idPrefix}-fps`}>Frame Rate</label>
                  <select
                    id={`${idPrefix}-fps`}
                    value={fps}
                    onChange={(e) => {
                      setFps(Number(e.target.value));
                    }}
                  >
                    <option value={24}>24 fps (Cinema)</option>
                    <option value={30}>30 fps (Standard)</option>
                    <option value={60}>60 fps (Smooth)</option>
                  </select>
                </div>
              </div>
            )}

            {isVideoFormat && (
              <label htmlFor={`${idPrefix}-xfade`} className="field-inline">
                <input
                  id={`${idPrefix}-xfade`}
                  type="checkbox"
                  checked={crossfade}
                  onChange={(e) => {
                    setCrossfade(e.target.checked);
                  }}
                />
                Enable crossfade between {project.kind === "video" ? "scenes" : "slides"}
              </label>
            )}

            {isImageFormat && (
              <div className="field">
                <span className="export-sublabel">Slide to Export</span>
                <div className="export-radio-row">
                  <label className="field-inline">
                    <input
                      type="radio"
                      name={`${idPrefix}-slide`}
                      checked={slideOption === "current"}
                      onChange={() => {
                        setSlideOption("current");
                      }}
                    />
                    Current Slide (#{activeSlideIndex + 1})
                  </label>
                  <label className="field-inline">
                    <input
                      type="radio"
                      name={`${idPrefix}-slide`}
                      checked={slideOption === "first"}
                      onChange={() => {
                        setSlideOption("first");
                      }}
                    />
                    First Slide (#1)
                  </label>
                </div>
              </div>
            )}

            {isZipFormat && (
              <div className="field">
                <label htmlFor={`${idPrefix}-zipfmt`}>Slide Image Format</label>
                <select
                  id={`${idPrefix}-zipfmt`}
                  value={zipImageFormat}
                  onChange={(e) => {
                    setZipImageFormat(e.target.value as "png" | "jpeg");
                  }}
                >
                  <option value="png">PNG (lossless)</option>
                  <option value="jpeg">JPEG (compact)</option>
                </select>
              </div>
            )}

            {showQualitySlider && (
              <div className="field">
                <div className="export-slider-head">
                  <label htmlFor={`${idPrefix}-qual`}>Quality</label>
                  <span>{quality}%</span>
                </div>
                <input
                  id={`${idPrefix}-qual`}
                  type="range"
                  min={1}
                  max={100}
                  value={quality}
                  onChange={(e) => {
                    setQuality(Number(e.target.value));
                  }}
                />
              </div>
            )}
          </div>

          <div className="export-section">
            <span className="field-group-title">Output Destination</span>
            <div className="export-radio-row">
              <label className="field-inline">
                <input
                  type="radio"
                  name={`${idPrefix}-dest`}
                  checked={destination === "drive"}
                  disabled={!driveConnected}
                  onChange={() => {
                    setDestination("drive");
                  }}
                />
                Google Drive{driveConnected ? "" : " (not connected)"}
              </label>
              <label className="field-inline">
                <input
                  type="radio"
                  name={`${idPrefix}-dest`}
                  checked={destination === "local"}
                  onChange={() => {
                    setDestination("local");
                  }}
                />
                Local folder
              </label>
            </div>

            {destination === "drive" ? (
              <div className="field">
                <label htmlFor={`${idPrefix}-drive-folder`}>Drive folder</label>
                <input
                  id={`${idPrefix}-drive-folder`}
                  type="text"
                  value={driveFolder}
                  placeholder="Triptych Exports"
                  onChange={(e) => {
                    setDriveFolder(e.target.value);
                  }}
                />
                <small className="muted">Created in My Drive if it does not already exist.</small>
              </div>
            ) : (
              <div className="field">
                <label htmlFor={`${idPrefix}-local-dir`}>Local folder path</label>
                <input
                  id={`${idPrefix}-local-dir`}
                  type="text"
                  value={localDir}
                  placeholder="/Users/you/Exports"
                  onChange={(e) => {
                    setLocalDir(e.target.value);
                  }}
                />
                <small className="muted">
                  Saved as a normal unencrypted file. Leave blank to download through the browser.
                </small>
              </div>
            )}
          </div>

          {errorMsg && <div className="export-error">{errorMsg}</div>}

          {activeJob && (
            <div className="export-progress-box">
              <div className="export-progress-head">
                <span>
                  Status:{" "}
                  <strong className="export-status-label">
                    {activeJob.status === "running" && activeJob.stage ? STAGE_LABELS[activeJob.stage] : activeJob.status}
                  </strong>
                </span>
                <span>{Math.round(activeJob.progress * 100)}%</span>
              </div>
              <div className="export-progress-track">
                <div
                  className={
                    activeJob.status === "failed"
                      ? "export-progress-fill failed"
                      : activeJob.status === "completed"
                        ? "export-progress-fill completed"
                        : "export-progress-fill"
                  }
                  style={{ transform: `scaleX(${String(Math.max(0, Math.min(1, activeJob.progress)))})` }}
                />
              </div>
              {activeJob.status === "failed" && activeJob.error && (
                <div className="export-error">{activeJob.error}</div>
              )}
              {activeJob.status === "completed" && (
                <div className="export-completed-row">
                  {outputSummary && <div className="export-output-path">{outputSummary}</div>}
                  <a
                    href={`/api/projects/exports/${String(activeJob.id)}/download`}
                    download
                    className="export-download-link"
                  >
                    Download export
                  </a>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
