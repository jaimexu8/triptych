import { useEffect, useId, useLayoutEffect, useRef, useState, type DragEvent, type PointerEvent } from "react";
import { ChevronLeft, ChevronRight, Minus, Plus } from "lucide-react";
import { CLIP_DRAG_TYPE, DRAG_TYPE, parseDraggedMediaId } from "./drag";
import { insertionIndex } from "./timelineModel";
import { formatTimecode, parseTimecode } from "./timecode";
import type { Project, ProjectClip, ProjectPanel, ProjectSlide } from "./types";

const MIN_PPS = 2;
const MAX_PPS = 400;
const TRACK_PX = 44;
const SCENE_HEAD_PX = 26;

interface Props {
  project: Project;
  playhead: number;
  sceneIndex: number;
  selectedClipId: number | null;
  onSeek: (t: number) => void;
  onSelectClip: (clip: ProjectClip, panelId: number, at: number) => void;
  onMoveClip: (clipId: number, panelId: number, position: number) => Promise<boolean>;
  onAddMedia: (panelId: number, mediaIds: number[], position: number | null) => Promise<boolean>;
  onAddScene: () => Promise<boolean>;
  onDuplicateScene: (slideId: number) => Promise<boolean>;
  onDeleteScene: (slideId: number) => Promise<boolean>;
  onMoveScene: (slideId: number, toIndex: number) => Promise<boolean>;
  onSceneLength: (slideId: number, seconds: number | null) => Promise<boolean>;
  onSplit: () => void;
  onDeleteClip: () => void;
}

function tickStep(pps: number): number {
  const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
  return steps.find((s) => s * pps >= 70) ?? 1200;
}

export function Timeline({
  project,
  playhead,
  sceneIndex,
  selectedClipId,
  onSeek,
  onSelectClip,
  onMoveClip,
  onAddMedia,
  onAddScene,
  onDuplicateScene,
  onDeleteScene,
  onMoveScene,
  onSceneLength,
  onSplit,
  onDeleteClip,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [pps, setPps] = useState<number | null>(null);
  const [viewWidth, setViewWidth] = useState(800);
  const [drop, setDrop] = useState<{ panelId: number; index: number } | null>(null);
  const [lengthDraft, setLengthDraft] = useState<{ slideId: number; value: string } | null>(null);
  const draggingClip = useRef<{ id: number; panelId: number; index: number } | null>(null);
  const scrubbing = useRef(false);
  const lengthId = useId();

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      setViewWidth(el.clientWidth);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);

  const total = Math.max(1, project.total_duration);
  const fitted = Math.max(MIN_PPS, Math.min(MAX_PPS, (viewWidth - 40) / total));
  const scale = pps ?? fitted;
  const contentWidth = Math.max(total * scale + 120, viewWidth - 2);
  const step = tickStep(scale);
  const ticks: number[] = [];
  for (let t = 0; t <= total + step; t += step) ticks.push(t);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const x = playhead * scale;
    if (x < el.scrollLeft + 20 || x > el.scrollLeft + el.clientWidth - 20) el.scrollLeft = Math.max(0, x - el.clientWidth / 3);
  }, [playhead, scale]);

  const timeFromPointer = (clientX: number): number => {
    const el = scrollRef.current;
    if (!el) return 0;
    const rect = el.getBoundingClientRect();
    return Math.max(0, Math.min(project.total_duration, (clientX - rect.left + el.scrollLeft) / scale));
  };

  const rulerDown = (e: PointerEvent<HTMLDivElement>) => {
    scrubbing.current = true;
    e.currentTarget.setPointerCapture(e.pointerId);
    onSeek(timeFromPointer(e.clientX));
  };
  const rulerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (scrubbing.current) onSeek(timeFromPointer(e.clientX));
  };
  const rulerUp = (e: PointerEvent<HTMLDivElement>) => {
    scrubbing.current = false;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
  };

  const accepts = (e: DragEvent) =>
    e.dataTransfer.types.includes(CLIP_DRAG_TYPE) ||
    e.dataTransfer.types.includes(DRAG_TYPE) ||
    e.dataTransfer.types.includes("text/plain");

  const dropIndex = (e: DragEvent<HTMLDivElement>, slide: ProjectSlide, panel: ProjectPanel) => {
    const local = timeFromPointer(e.clientX) - slide.start;
    return insertionIndex(panel.clips, local);
  };

  const onTrackDragOver = (e: DragEvent<HTMLDivElement>, slide: ProjectSlide, panel: ProjectPanel) => {
    if (!accepts(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = e.dataTransfer.types.includes(CLIP_DRAG_TYPE) ? "move" : "copy";
    const index = dropIndex(e, slide, panel);
    if (drop?.panelId !== panel.id || drop.index !== index) setDrop({ panelId: panel.id, index });
  };

  const onTrackDrop = (e: DragEvent<HTMLDivElement>, slide: ProjectSlide, panel: ProjectPanel) => {
    e.preventDefault();
    setDrop(null);
    const index = dropIndex(e, slide, panel);
    const moving = draggingClip.current;
    draggingClip.current = null;
    if (e.dataTransfer.types.includes(CLIP_DRAG_TYPE) && moving) {
      const position = moving.panelId === panel.id && moving.index < index ? index - 1 : index;
      if (moving.panelId !== panel.id || position !== moving.index) void onMoveClip(moving.id, panel.id, position);
      return;
    }
    const mediaId = parseDraggedMediaId(e.dataTransfer);
    if (mediaId !== null) void onAddMedia(panel.id, [mediaId], index);
  };

  const scene = project.slides[sceneIndex];
  const lengthValue =
    scene && lengthDraft?.slideId === scene.id
      ? lengthDraft.value
      : scene?.duration_override != null
        ? formatTimecode(scene.duration_override)
        : "";
  const commitLength = (raw: string) => {
    if (!scene) return;
    setLengthDraft(null);
    if (!raw.trim()) {
      if (scene.duration_override !== null) void onSceneLength(scene.id, null);
      return;
    }
    const seconds = parseTimecode(raw);
    if (seconds !== null && seconds >= 0.5 && seconds <= 3600 && seconds !== scene.duration_override) {
      void onSceneLength(scene.id, seconds);
    }
  };

  return (
    <section className="timeline" aria-label="Timeline">
      <div className="timeline-toolbar">
        <span className="timeline-time" aria-live="off">
          {formatTimecode(playhead, 1)} / {formatTimecode(project.total_duration, 1)}
        </span>
        <div className="timeline-group" role="group" aria-label="Zoom">
          <button
            type="button"
            className="icon-btn"
            aria-label="Zoom out"
            title="Zoom out"
            onClick={() => { setPps(Math.max(MIN_PPS, scale / 1.5)); }}
          >
            <Minus size={14} strokeWidth={1.5} aria-hidden="true" />
          </button>
          <button type="button" title="Fit the whole video" onClick={() => { setPps(null); }}>
            Fit
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Zoom in"
            title="Zoom in"
            onClick={() => { setPps(Math.min(MAX_PPS, scale * 1.5)); }}
          >
            <Plus size={14} strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>
        <div className="timeline-group" role="group" aria-label="Clip">
          <button type="button" disabled={selectedClipId === null} title="Split the selected clip at the playhead (S)" onClick={onSplit}>
            Split
          </button>
          <button type="button" className="danger" disabled={selectedClipId === null} title="Remove the selected clip (Delete)" onClick={onDeleteClip}>
            Remove clip
          </button>
        </div>
        {scene && (
          <div className="timeline-group" role="group" aria-label={`Scene ${String(sceneIndex + 1)}`}>
            <span className="timeline-label">Scene {sceneIndex + 1}</span>
            <button
              type="button"
              className="icon-btn"
              aria-label="Move scene earlier"
              disabled={sceneIndex === 0}
              onClick={() => void onMoveScene(scene.id, sceneIndex - 1)}
            >
              <ChevronLeft size={14} strokeWidth={1.5} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="icon-btn"
              aria-label="Move scene later"
              disabled={sceneIndex >= project.slides.length - 1}
              onClick={() => void onMoveScene(scene.id, sceneIndex + 1)}
            >
              <ChevronRight size={14} strokeWidth={1.5} aria-hidden="true" />
            </button>
            <label htmlFor={lengthId} className="timeline-label">
              Length
            </label>
            <input
              id={lengthId}
              className="timeline-length"
              type="text"
              inputMode="decimal"
              placeholder={`Auto (${formatTimecode(scene.effective_duration)})`}
              title="Scene length in minutes:seconds. Leave empty to fit its clips."
              value={lengthValue}
              onChange={(e) => {
                setLengthDraft({ slideId: scene.id, value: e.target.value });
              }}
              onBlur={(e) => {
                commitLength(e.target.value);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
                else if (e.key === "Escape") {
                  setLengthDraft(null);
                  e.currentTarget.blur();
                }
              }}
            />
            <button type="button" onClick={() => void onDuplicateScene(scene.id)}>
              Duplicate
            </button>
            <button type="button" className="danger" disabled={project.slides.length <= 1} onClick={() => void onDeleteScene(scene.id)}>
              Delete
            </button>
          </div>
        )}
        <button type="button" className="timeline-add-scene" title="Add a scene with its own layout" onClick={() => void onAddScene()}>
          <Plus size={14} strokeWidth={1.5} aria-hidden="true" />
          <span>Scene</span>
        </button>
      </div>

      <div className="timeline-scroll" ref={scrollRef}>
        <div className="timeline-content" style={{ width: contentWidth }}>
          <div
            className="timeline-ruler"
            role="slider"
            tabIndex={-1}
            aria-label="Playhead"
            aria-valuemin={0}
            aria-valuemax={project.total_duration}
            aria-valuenow={playhead}
            aria-valuetext={formatTimecode(playhead)}
            onPointerDown={rulerDown}
            onPointerMove={rulerMove}
            onPointerUp={rulerUp}
            onPointerCancel={rulerUp}
          >
            {ticks.map((t) => (
              <span key={t} className="timeline-tick" style={{ left: t * scale }}>
                {formatTimecode(t, step < 1 ? 1 : 0)}
              </span>
            ))}
          </div>
          <div
            className="timeline-scenes"
            style={{ height: SCENE_HEAD_PX + TRACK_PX * Math.max(1, ...project.slides.map((sl) => sl.panels.length)) }}
          >
            {project.slides.map((slide, idx) => (
              <div
                key={slide.id}
                className={idx === sceneIndex ? "timeline-scene current" : "timeline-scene"}
                style={{ left: slide.start * scale, width: Math.max(8, slide.effective_duration * scale) }}
                data-scene-index={idx}
              >
                <button
                  type="button"
                  className="timeline-scene-head"
                  title={`Scene ${String(idx + 1)}, ${formatTimecode(slide.effective_duration)}`}
                  onClick={() => {
                    onSeek(slide.start);
                  }}
                >
                  Scene {idx + 1}
                </button>
                {slide.panels.map((panel) => (
                  <div
                    key={panel.id}
                    className={drop?.panelId === panel.id ? "timeline-track drop-over" : "timeline-track"}
                    data-panel-id={panel.id}
                    aria-label={`Scene ${String(idx + 1)} track ${String(panel.panel_index + 1)}`}
                    onDragOver={(e) => {
                      onTrackDragOver(e, slide, panel);
                    }}
                    onDragLeave={(e) => {
                      if (!e.currentTarget.contains(e.relatedTarget as Node | null) && drop?.panelId === panel.id) setDrop(null);
                    }}
                    onDrop={(e) => {
                      onTrackDrop(e, slide, panel);
                    }}
                  >
                    {panel.clips.length === 0 && <span className="timeline-track-empty">Drop videos or images here</span>}
                    {panel.clips.map((clip, clipIdx) => (
                      <button
                        key={clip.id}
                        type="button"
                        draggable
                        className={[
                          "timeline-clip",
                          clip.media?.type === "image" ? "image" : "",
                          clip.source_deleted ? "deleted" : "",
                          clip.id === selectedClipId ? "selected" : "",
                        ]
                          .filter(Boolean)
                          .join(" ")}
                        style={{ left: clip.start * scale, width: Math.max(4, clip.duration * scale - 2) }}
                        title={`${clip.media?.name ?? "Missing file"} · ${formatTimecode(clip.duration, 2)}`}
                        aria-label={`${clip.media?.name ?? "Missing file"}, ${formatTimecode(clip.duration, 2)}`}
                        aria-pressed={clip.id === selectedClipId}
                        onClick={(e) => {
                          onSelectClip(clip, panel.id, timeFromPointer(e.clientX));
                        }}
                        onDragStart={(e) => {
                          draggingClip.current = { id: clip.id, panelId: panel.id, index: clipIdx };
                          e.dataTransfer.setData(CLIP_DRAG_TYPE, String(clip.id));
                          e.dataTransfer.effectAllowed = "move";
                        }}
                        onDragEnd={() => {
                          draggingClip.current = null;
                          setDrop(null);
                        }}
                      >
                        {clip.media?.has_thumb && <img src={`/api/media/${String(clip.media.id)}/thumb`} alt="" draggable={false} />}
                        <span className="timeline-clip-name">{clip.media?.name ?? "Missing file"}</span>
                        <span className="timeline-clip-dur">{formatTimecode(clip.duration, 1)}</span>
                      </button>
                    ))}
                    {drop?.panelId === panel.id && (
                      <span
                        className="timeline-insert"
                        style={{
                          left:
                            drop.index < panel.clips.length
                              ? (panel.clips[drop.index]?.start ?? 0) * scale
                              : panel.track_duration * scale,
                        }}
                      />
                    )}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="timeline-playhead" style={{ left: playhead * scale }} />
        </div>
      </div>
    </section>
  );
}
