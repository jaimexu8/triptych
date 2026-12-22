import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { videoPlaybackUrl } from "./media";
import { clampTrim } from "./timelineModel";
import { formatTimecode, parseTimecode } from "./timecode";
import type { ProjectClip } from "./types";

const FRAME_COUNT = 12;
const filmstripCache = new Map<number, string[]>();

function useFilmstrip(mediaId: number, ext: string, duration: number): string[] {
  const [frames, setFrames] = useState<{ mediaId: number; urls: string[] }>({ mediaId: 0, urls: [] });

  useEffect(() => {
    if (filmstripCache.has(mediaId)) return;
    let cancelled = false;
    const vid = document.createElement("video");
    vid.muted = true;
    vid.preload = "auto";
    vid.src = videoPlaybackUrl(mediaId, ext);
    const canvas = document.createElement("canvas");
    const urls: string[] = [];
    let index = 0;
    const seekNext = () => {
      vid.currentTime = Math.min(Math.max(0, duration - 0.05), ((index + 0.5) / FRAME_COUNT) * duration);
    };
    vid.onloadeddata = () => {
      const ratio = vid.videoWidth > 0 ? vid.videoHeight / vid.videoWidth : 9 / 16;
      canvas.width = 96;
      canvas.height = Math.max(1, Math.round(96 * ratio));
      seekNext();
    };
    vid.onseeked = () => {
      if (cancelled) return;
      canvas.getContext("2d")?.drawImage(vid, 0, 0, canvas.width, canvas.height);
      urls.push(canvas.toDataURL("image/jpeg", 0.6));
      index += 1;
      setFrames({ mediaId, urls: [...urls] });
      if (index < FRAME_COUNT) seekNext();
      else {
        filmstripCache.set(mediaId, urls);
        vid.removeAttribute("src");
        vid.load();
      }
    };
    return () => {
      cancelled = true;
      vid.removeAttribute("src");
      vid.load();
    };
  }, [mediaId, ext, duration]);

  return filmstripCache.get(mediaId) ?? (frames.mediaId === mediaId ? frames.urls : []);
}

interface Props {
  clip: ProjectClip;
  sourceDuration: number;
  onScrub: (time: number | null) => void;
  onCommit: (trim: { in_point: number; out_point: number }) => Promise<boolean>;
}

type Edge = "in" | "out";

export function TrimBar({ clip, sourceDuration, onScrub, onCommit }: Props) {
  const media = clip.media;
  const committed = { in_point: clip.in_point, out_point: clip.out_point ?? sourceDuration };
  const [draft, setDraft] = useState<{ clipId: number; edge: Edge; in_point: number; out_point: number } | null>(null);
  const [text, setText] = useState<{ clipId: number; edge: Edge; value: string } | null>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  const frames = useFilmstrip(media?.id ?? 0, media?.ext ?? "", sourceDuration);
  const startId = useId();
  const endId = useId();

  const live = draft?.clipId === clip.id ? draft : { ...committed, edge: null };
  const pct = (t: number) => `${String((t / sourceDuration) * 100)}%`;

  const timeAt = (clientX: number): number => {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return 0;
    return Math.max(0, Math.min(sourceDuration, ((clientX - rect.left) / rect.width) * sourceDuration));
  };

  const begin = (edge: Edge) => (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    setDraft({ clipId: clip.id, edge, ...committed });
    onScrub(edge === "in" ? committed.in_point : committed.out_point);
  };

  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (draft?.clipId !== clip.id) return;
    const next = clampTrim(draft.edge, timeAt(e.clientX), draft, sourceDuration);
    setDraft({ ...draft, ...next });
    onScrub(draft.edge === "in" ? next.in_point : Math.max(next.in_point, next.out_point - 0.04));
  };

  const finish = (e: PointerEvent<HTMLDivElement>) => {
    if (draft?.clipId !== clip.id) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    const next = { in_point: draft.in_point, out_point: draft.out_point };
    onScrub(null);
    if (next.in_point === committed.in_point && next.out_point === committed.out_point) {
      setDraft(null);
      return;
    }
    void onCommit(next).finally(() => {
      setDraft(null);
    });
  };

  const nudge = (edge: Edge) => (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 1 : 0.1;
    const delta = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
    if (delta === 0) return;
    e.preventDefault();
    const value = (edge === "in" ? committed.in_point : committed.out_point) + delta;
    void onCommit(clampTrim(edge, value, committed, sourceDuration));
  };

  const commitText = (edge: Edge, raw: string) => {
    const value = parseTimecode(raw);
    setText(null);
    if (value === null) return;
    const next = clampTrim(edge, value, committed, sourceDuration);
    if (next.in_point !== committed.in_point || next.out_point !== committed.out_point) void onCommit(next);
  };

  const field = (edge: Edge, id: string, label: string) => {
    const value =
      text?.clipId === clip.id && text.edge === edge
        ? text.value
        : formatTimecode(edge === "in" ? live.in_point : live.out_point, 2);
    return (
      <label htmlFor={id} className="trim-field">
        <span>{label}</span>
        <input
          id={id}
          type="text"
          inputMode="decimal"
          value={value}
          onChange={(e) => {
            setText({ clipId: clip.id, edge, value: e.target.value });
          }}
          onBlur={(e) => {
            commitText(edge, e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur();
            else if (e.key === "Escape") {
              setText(null);
              e.currentTarget.blur();
            }
          }}
        />
      </label>
    );
  };

  const handle = (edge: Edge) => {
    const at = edge === "in" ? live.in_point : live.out_point;
    return (
      <div
        className={`trim-handle trim-handle-${edge}`}
        style={{ left: pct(at) }}
        role="slider"
        tabIndex={0}
        aria-label={edge === "in" ? "Clip start" : "Clip end"}
        aria-valuemin={0}
        aria-valuemax={sourceDuration}
        aria-valuenow={at}
        aria-valuetext={formatTimecode(at, 2)}
        onPointerDown={begin(edge)}
        onPointerMove={move}
        onPointerUp={finish}
        onPointerCancel={finish}
        onKeyDown={nudge(edge)}
      />
    );
  };

  return (
    <section className="trim-bar" aria-label="Trim clip">
      <div className="trim-head">
        <span className="trim-title" title={media?.name}>
          Trim {media?.name ?? "clip"}
        </span>
        {field("in", startId, "Start")}
        {field("out", endId, "End")}
        <span className="trim-length">Length {formatTimecode(live.out_point - live.in_point, 2)}</span>
      </div>
      <div className="trim-track" ref={trackRef}>
        <div className="trim-film" aria-hidden="true">
          {Array.from({ length: FRAME_COUNT }, (_, i) => {
            const url = frames[i];
            return url ? <img key={i} src={url} alt="" draggable={false} /> : <span key={i} className="trim-film-blank" />;
          })}
        </div>
        <div className="trim-dim" style={{ left: 0, width: pct(live.in_point) }} />
        <div className="trim-dim" style={{ left: pct(live.out_point), right: 0 }} />
        <div className="trim-window" style={{ left: pct(live.in_point), width: pct(live.out_point - live.in_point) }} />
        {handle("in")}
        {handle("out")}
      </div>
      <button
        type="button"
        className="trim-whole"
        disabled={committed.in_point === 0 && clip.out_point === null}
        onClick={() => void onCommit({ in_point: 0, out_point: sourceDuration })}
      >
        Use whole video
      </button>
    </section>
  );
}
