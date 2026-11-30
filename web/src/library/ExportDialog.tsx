import { useEffect, useRef, useState } from "react";
import { getJson, send } from "../api";
import type { ExportFormatsInfo, ExportJob, Project } from "./types";

interface Props {
  project: Project;
  activeSlideIndex: number;
  onClose: () => void;
  onToast: (msg: string) => void;
}

export function ExportDialog({ project, activeSlideIndex, onClose, onToast }: Props) {
  const [formatsInfo, setFormatsInfo] = useState<ExportFormatsInfo | null>(null);
  const [loadingFormats, setLoadingFormats] = useState(true);

  // Export parameters
  const [selectedFormat, setSelectedFormat] = useState<string>("png");
  const [resolution, setResolution] = useState<string>("1080p");
  const [quality, setQuality] = useState<number>(90);
  const [videoQuality, setVideoQuality] = useState<string>("high");
  const [fps, setFps] = useState<number>(30);
  const [crossfade, setCrossfade] = useState<boolean>(project.crossfade > 0);
  const [slideOption, setSlideOption] = useState<"current" | "first">("current");

  // Job tracking
  const [activeJob, setActiveJob] = useState<ExportJob | null>(null);
  const [exporting, setExporting] = useState<boolean>(false);
  const pollTimerRef = useRef<number | null>(null);

  useEffect(() => {
    getJson<ExportFormatsInfo>(`/api/projects/${String(project.id)}/export/formats`)
      .then((info) => {
        setFormatsInfo(info);
        if (info.suggested === "image") {
          setSelectedFormat("png");
        } else {
          setSelectedFormat(info.suggested);
        }
        setLoadingFormats(false);
      })
      .catch(() => {
        setLoadingFormats(false);
      });
  }, [project.id]);

  const pollJobStatus = (jobId: number) => {
    getJson<ExportJob>(`/api/projects/exports/${String(jobId)}`)
      .then((job) => {
        setActiveJob(job);
        if (job.status === "completed") {
          setExporting(false);
          onToast("Export completed!");
        } else if (job.status === "failed") {
          setExporting(false);
          onToast(`Export failed: ${job.error ?? "Unknown error"}`);
        } else if (job.status === "cancelled") {
          setExporting(false);
          onToast("Export cancelled");
        } else {
          // Keep polling every 500ms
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

    const targetSlideIdx = slideOption === "current" ? activeSlideIndex : 0;
    const settings: Record<string, unknown> = {
      slide_index: targetSlideIdx,
      quality,
      resolution,
      fps,
      quality_preset: videoQuality,
      crossfade,
    };

    try {
      const job = await send<ExportJob>("POST", `/api/projects/${String(project.id)}/export`, {
        format: selectedFormat,
        settings,
      });
      setActiveJob(job);
      pollJobStatus(job.id);
    } catch {
      setExporting(false);
      onToast("Failed to start export");
    }
  };

  const handleCancelExport = async () => {
    if (!activeJob) return;
    try {
      await send<ExportJob>("DELETE", `/api/projects/exports/${String(activeJob.id)}`);
      onToast("Export cancelled");
      if (pollTimerRef.current !== null) {
        clearTimeout(pollTimerRef.current);
      }
      setExporting(false);
      setActiveJob((prev) => (prev ? { ...prev, status: "cancelled" } : null));
    } catch {
      onToast("Failed to cancel export");
    }
  };

  const isVideoFormat = selectedFormat === "mp4" || selectedFormat === "webm";
  const isImageFormat = selectedFormat === "png" || selectedFormat === "jpeg" || selectedFormat === "image";

  return (
    <div
      className="modal-backdrop"
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.65)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 1000,
      }}
    >
      <div
        className="modal export-modal"
        onClick={(e) => {
          e.stopPropagation();
        }}
        style={{
          background: "var(--color-bg-surface, #24242c)",
          padding: 24,
          borderRadius: 8,
          width: 520,
          maxWidth: "92vw",
          border: "1px solid var(--color-border, #444)",
        }}
      >
        <h3 style={{ margin: "0 0 16px 0", display: "flex", alignItems: "center", gap: 8 }}>
          📤 Export Project
        </h3>

        {loadingFormats ? (
          <div style={{ padding: 24, textAlign: "center", color: "var(--color-text-muted)" }}>
            Analyzing project contents…
          </div>
        ) : (
          <div>
            {/* Format Selection */}
            <div style={{ marginBottom: 18 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: "var(--color-text-muted)" }}>
                Format:
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                {formatsInfo?.has_video ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("mp4");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "mp4" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "mp4" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>MP4 Video (H.264)</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Suggested for videos</div>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("webm");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "webm" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "webm" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>WebM Video (VP9)</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Web-optimized open video</div>
                    </button>
                  </>
                ) : formatsInfo?.total_slides && formatsInfo.total_slides > 1 ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("pdf");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "pdf" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "pdf" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>PDF Document</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Suggested (1 page per slide)</div>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("mp4");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "mp4" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "mp4" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>MP4 Slideshow</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Video with slide timings</div>
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("png");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "png" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "png" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>Single Image (PNG)</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Lossless image</div>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFormat("jpeg");
                      }}
                      style={{
                        padding: "10px",
                        borderRadius: 6,
                        border: selectedFormat === "jpeg" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                        background: selectedFormat === "jpeg" ? "rgba(79,140,246,0.15)" : "transparent",
                        color: "inherit",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: 13 }}>Single Image (JPEG)</div>
                      <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Compact image</div>
                    </button>
                  </>
                )}

                {/* Additional Offered Formats */}
                <button
                  type="button"
                  onClick={() => {
                    setSelectedFormat("zip_images");
                  }}
                  style={{
                    padding: "10px",
                    borderRadius: 6,
                    border: selectedFormat === "zip_images" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                    background: selectedFormat === "zip_images" ? "rgba(79,140,246,0.15)" : "transparent",
                    color: "inherit",
                    cursor: "pointer",
                    textAlign: "left",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 13 }}>ZIP Archive</div>
                  <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>ZIP of slides / posters</div>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedFormat("pdf");
                  }}
                  style={{
                    padding: "10px",
                    borderRadius: 6,
                    border: selectedFormat === "pdf" ? "2px solid var(--color-accent, #4f8cf6)" : "1px solid var(--color-border, #444)",
                    background: selectedFormat === "pdf" ? "rgba(79,140,246,0.15)" : "transparent",
                    color: "inherit",
                    cursor: "pointer",
                    textAlign: "left",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 13 }}>PDF</div>
                  <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>Document export</div>
                </button>
              </div>
            </div>

            {/* Format Settings */}
            <div style={{ marginBottom: 20 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: "var(--color-text-muted)" }}>
                Export Settings:
              </div>

              {isVideoFormat && (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10, marginBottom: 12 }}>
                  <div>
                    <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Resolution</label>
                    <select
                      value={resolution}
                      onChange={(e) => {
                        setResolution(e.target.value);
                      }}
                      style={{
                        width: "100%",
                        padding: "6px 8px",
                        background: "var(--color-bg)",
                        border: "1px solid var(--color-border, #444)",
                        color: "inherit",
                        borderRadius: 4,
                        fontSize: 12,
                      }}
                    >
                      <option value="1080p">1080p (Full HD)</option>
                      <option value="720p">720p (HD)</option>
                      <option value="4k">4K (Ultra HD)</option>
                      <option value="canvas">Canvas Size ({project.width}×{project.height})</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Quality</label>
                    <select
                      value={videoQuality}
                      onChange={(e) => {
                        setVideoQuality(e.target.value);
                      }}
                      style={{
                        width: "100%",
                        padding: "6px 8px",
                        background: "var(--color-bg)",
                        border: "1px solid var(--color-border, #444)",
                        color: "inherit",
                        borderRadius: 4,
                        fontSize: 12,
                      }}
                    >
                      <option value="high">High</option>
                      <option value="medium">Medium</option>
                      <option value="low">Fast / Low</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Frame Rate</label>
                    <select
                      value={fps}
                      onChange={(e) => {
                        setFps(Number(e.target.value));
                      }}
                      style={{
                        width: "100%",
                        padding: "6px 8px",
                        background: "var(--color-bg)",
                        border: "1px solid var(--color-border, #444)",
                        color: "inherit",
                        borderRadius: 4,
                        fontSize: 12,
                      }}
                    >
                      <option value={30}>30 fps (Standard)</option>
                      <option value={24}>24 fps (Cinema)</option>
                      <option value={60}>60 fps (Smooth)</option>
                    </select>
                  </div>
                </div>
              )}

              {isImageFormat && (
                <div style={{ marginBottom: 12 }}>
                  <label style={{ display: "block", fontSize: 12, marginBottom: 4 }}>Slide to Export</label>
                  <div style={{ display: "flex", gap: 12 }}>
                    <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                      <input
                        type="radio"
                        checked={slideOption === "current"}
                        onChange={() => {
                          setSlideOption("current");
                        }}
                      />
                      Current Slide (#{activeSlideIndex + 1})
                    </label>
                    <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                      <input
                        type="radio"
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

              {(selectedFormat === "jpeg" || selectedFormat === "pdf") && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                    <label>Quality: {quality}%</label>
                  </div>
                  <input
                    type="range"
                    min={40}
                    max={100}
                    value={quality}
                    onChange={(e) => {
                      setQuality(Number(e.target.value));
                    }}
                    style={{ width: "100%" }}
                  />
                </div>
              )}

              {isVideoFormat && (
                <div>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={crossfade}
                      onChange={(e) => {
                        setCrossfade(e.target.checked);
                      }}
                    />
                    Enable crossfade between slides
                  </label>
                </div>
              )}
            </div>

            {/* Active Job Progress View */}
            {activeJob && (
              <div
                style={{
                  padding: 12,
                  background: "rgba(0,0,0,0.3)",
                  borderRadius: 6,
                  marginBottom: 16,
                  border: "1px solid var(--color-border, #444)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 6 }}>
                  <span>Status: <strong style={{ textTransform: "capitalize" }}>{activeJob.status}</strong></span>
                  <span>{Math.round(activeJob.progress * 100)}%</span>
                </div>
                <div style={{ height: 6, background: "rgba(255,255,255,0.1)", borderRadius: 3, overflow: "hidden" }}>
                  <div
                    style={{
                      height: "100%",
                      width: `${String(activeJob.progress * 100)}%`,
                      background: activeJob.status === "failed" ? "#f66" : "var(--color-accent, #4f8cf6)",
                      transition: "width 0.3s ease",
                    }}
                  />
                </div>
                {activeJob.status === "completed" && (
                  <div style={{ marginTop: 10, textAlign: "center" }}>
                    <a
                      href={`/api/projects/exports/${String(activeJob.id)}/download`}
                      download
                      style={{
                        display: "inline-block",
                        padding: "8px 16px",
                        background: "var(--color-accent, #4f8cf6)",
                        color: "#fff",
                        borderRadius: 4,
                        textDecoration: "none",
                        fontSize: 13,
                        fontWeight: 600,
                      }}
                    >
                      💾 Download Export
                    </a>
                  </div>
                )}
              </div>
            )}

            {/* Actions */}
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
              <button
                type="button"
                onClick={onClose}
                style={{
                  padding: "8px 14px",
                  background: "transparent",
                  border: "1px solid var(--color-border, #444)",
                  color: "inherit",
                  borderRadius: 4,
                  cursor: "pointer",
                }}
              >
                {activeJob?.status === "completed" ? "Close" : "Cancel"}
              </button>

              {exporting && activeJob?.status === "running" ? (
                <button
                  type="button"
                  onClick={() => void handleCancelExport()}
                  style={{
                    padding: "8px 16px",
                    background: "#722",
                    color: "#f66",
                    border: "none",
                    borderRadius: 4,
                    cursor: "pointer",
                  }}
                >
                  Cancel Export
                </button>
              ) : (
                <button
                  type="button"
                  className="btn-start-export"
                  disabled={exporting}
                  onClick={() => void handleStartExport()}
                  style={{
                    padding: "8px 18px",
                    background: "var(--color-accent, #4f8cf6)",
                    color: "#fff",
                    border: "none",
                    borderRadius: 4,
                    cursor: "pointer",
                    fontWeight: 500,
                  }}
                >
                  {exporting ? "Exporting…" : "Export"}
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
