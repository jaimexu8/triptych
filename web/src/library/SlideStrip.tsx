import { useId, useRef, useState, type DragEvent } from "react";
import { SLIDE_DRAG_TYPE } from "./drag";
import { formatTimecode, parseTimecode } from "./timecode";
import type { ProjectSlide } from "./types";

interface Props {
  slides: readonly ProjectSlide[];
  activeSlideIndex: number;
  onSelectSlide: (index: number) => void;
  onAddSlide: () => Promise<boolean>;
  onDuplicateSlide: (slideId: number) => Promise<boolean>;
  onDeleteSlide: (slideId: number) => Promise<boolean>;
  onReorderSlides: (slideIds: number[], nextActiveSlideId: number) => Promise<boolean>;
  onUpdateDuration: (duration: number | null) => Promise<boolean>;
}

export function SlideStrip({
  slides,
  activeSlideIndex,
  onSelectSlide,
  onAddSlide,
  onDuplicateSlide,
  onDeleteSlide,
  onReorderSlides,
  onUpdateDuration,
}: Props) {
  const [dragSlideId, setDragSlideId] = useState<number | null>(null);
  const [overSlideId, setOverSlideId] = useState<number | null>(null);
  const [durationDraft, setDurationDraft] = useState<{ slideId: number; value: string } | null>(null);
  const skipBlurCommit = useRef(false);
  const durationInputId = useId();

  const currentSlide = slides[activeSlideIndex] ?? slides[0];
  const durationValue =
    currentSlide && durationDraft?.slideId === currentSlide.id
      ? durationDraft.value
      : currentSlide?.duration_override !== null && currentSlide?.duration_override !== undefined
        ? formatTimecode(currentSlide.duration_override)
        : "";

  const commitDuration = (slide: ProjectSlide, raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed) {
      if (slide.duration_override !== null) {
        void onUpdateDuration(null);
      }
      return;
    }
    const num = parseTimecode(trimmed);
    if (num !== null && num >= 1 && num <= 3600 && num !== slide.duration_override) {
      void onUpdateDuration(num);
    }
  };

  const moveSlide = (fromIdx: number, toIdx: number) => {
    if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0 || fromIdx >= slides.length || toIdx >= slides.length) return;
    const ids = slides.map((s) => s.id);
    const [moved] = ids.splice(fromIdx, 1);
    if (moved === undefined) return;
    ids.splice(toIdx, 0, moved);
    void onReorderSlides(ids, moved);
  };

  const handleDragStart = (e: DragEvent, slideId: number) => {
    setDragSlideId(slideId);
    e.dataTransfer.setData(SLIDE_DRAG_TYPE, String(slideId));
    e.dataTransfer.effectAllowed = "move";
  };

  const handleDragOver = (e: DragEvent, targetSlideId: number) => {
    if (!e.dataTransfer.types.includes(SLIDE_DRAG_TYPE)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    if (overSlideId !== targetSlideId) setOverSlideId(targetSlideId);
  };

  const handleDrop = (e: DragEvent, targetSlideId: number) => {
    e.preventDefault();
    const raw = e.dataTransfer.getData(SLIDE_DRAG_TYPE);
    const sourceId = raw ? Number(raw) : dragSlideId;
    setDragSlideId(null);
    setOverSlideId(null);
    if (sourceId === null || !Number.isFinite(sourceId) || sourceId === targetSlideId) return;
    const fromIdx = slides.findIndex((s) => s.id === sourceId);
    const toIdx = slides.findIndex((s) => s.id === targetSlideId);
    moveSlide(fromIdx, toIdx);
  };

  return (
    <footer className="slide-strip" aria-label="Slides">
      <div className="slide-strip-list">
        {slides.map((s, idx) => {
          const isActive = idx === activeSlideIndex;
          const isOver = overSlideId === s.id && dragSlideId !== s.id;
          const filledCount = s.panels.filter((p) => p.media !== null).length;
          return (
            <button
              key={s.id}
              type="button"
              className={isOver ? "slide-thumb-btn drop-over" : "slide-thumb-btn"}
              aria-current={isActive ? "true" : undefined}
              aria-label={`Slide ${String(idx + 1)}, ${String(filledCount)} of ${String(s.panels.length)} panels filled, ${formatTimecode(s.effective_duration)}`}
              data-slide-id={s.id}
              draggable
              onClick={() => {
                onSelectSlide(idx);
              }}
              onDragStart={(e) => {
                handleDragStart(e, s.id);
              }}
              onDragOver={(e) => {
                handleDragOver(e, s.id);
              }}
              onDragLeave={() => {
                if (overSlideId === s.id) setOverSlideId(null);
              }}
              onDrop={(e) => {
                handleDrop(e, s.id);
              }}
              onDragEnd={() => {
                setDragSlideId(null);
                setOverSlideId(null);
              }}
            >
              <span className="slide-thumb-box">#{idx + 1}</span>
              <span className="slide-thumb-dur">{formatTimecode(s.effective_duration)}</span>
            </button>
          );
        })}

        <button
          type="button"
          className="slide-add-btn"
          aria-label="Add slide"
          title="Add slide"
          onClick={() => {
            void onAddSlide();
          }}
        >
          +
        </button>
      </div>

      {currentSlide && (
        <div className="slide-strip-controls">
          <button
            type="button"
            aria-label="Move slide left"
            title="Move slide left"
            disabled={activeSlideIndex <= 0}
            onClick={() => {
              moveSlide(activeSlideIndex, activeSlideIndex - 1);
            }}
          >
            ←
          </button>
          <button
            type="button"
            aria-label="Move slide right"
            title="Move slide right"
            disabled={activeSlideIndex >= slides.length - 1}
            onClick={() => {
              moveSlide(activeSlideIndex, activeSlideIndex + 1);
            }}
          >
            →
          </button>

          <label htmlFor={durationInputId}>Duration (m:ss):</label>
          <input
            id={durationInputId}
            className="slide-duration-input"
            type="text"
            inputMode="decimal"
            title="Minutes:seconds, for example 0:05 or 1:30. Leave empty for automatic."
            placeholder="Auto"
            value={durationValue}
            onChange={(e) => {
              setDurationDraft({ slideId: currentSlide.id, value: e.target.value });
            }}
            onBlur={() => {
              if (skipBlurCommit.current) {
                skipBlurCommit.current = false;
                return;
              }
              if (durationDraft?.slideId === currentSlide.id) {
                commitDuration(currentSlide, durationDraft.value);
                setDurationDraft(null);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                e.currentTarget.blur();
              } else if (e.key === "Escape") {
                e.preventDefault();
                skipBlurCommit.current = true;
                setDurationDraft(null);
                e.currentTarget.blur();
              }
            }}
          />
          <button
            type="button"
            onClick={() => {
              void onDuplicateSlide(currentSlide.id);
            }}
          >
            Duplicate
          </button>
          <button
            type="button"
            className="danger"
            disabled={slides.length <= 1}
            onClick={() => {
              void onDeleteSlide(currentSlide.id);
            }}
          >
            Delete
          </button>
        </div>
      )}
    </footer>
  );
}
