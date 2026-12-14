import { memo, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Cloud, CloudDownload } from "lucide-react";
import { getJson } from "../api";
import { FolderPopover, loadFolderPreview } from "./FolderPopover";
import { ImportantMark } from "./ImportantMark";
import { FolderMosaic, ZipMosaic } from "./Mosaic";
import { formatDuration } from "./format";
import { type ItemHandlers, useItemEvents } from "./itemEvents";
import { BROWSER_VIDEO, fileUrl, requestThumbOnInteraction, thumbUrl } from "./media";
import type { Item, MediaItem, ReelInfo } from "./types";
import { ZipPopover } from "./ZipPopover";

const HOVER_DELAY_MS = 400;

const LOCATION_LABELS = { local: "On this computer", cloud: "Cloud only", cached: "Cached", pinned: "Synced" } as const;
const REEL_POLL_MS = 700;

function LocationIcon({ location }: { location: "cloud" | "cached" | "pinned" }) {
  if (location === "cloud") return <Cloud size={12} strokeWidth={1.75} aria-hidden="true" />;
  if (location === "cached") return <CloudDownload size={12} strokeWidth={1.75} aria-hidden="true" />;
  return <CheckCircle2 size={12} strokeWidth={1.75} aria-hidden="true" />;
}

interface TileProps extends ItemHandlers {
  item: Item | undefined;
  index: number;
  left: number;
  top: number;
  width: number;
  height: number;
  frame: number;
  selected: boolean;
  focused: boolean;
  hoverPreviews: boolean;
}

function TileImpl(props: TileProps) {
  const { item, index, left, top, width, height, frame, selected, focused, hoverPreviews } = props;
  const [hovering, setHovering] = useState(false);
  const [anchor, setAnchor] = useState<DOMRect | null>(null);
  const timer = useRef<number | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const { over, events } = useItemEvents(index, item, props);

  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );

  const interacted = selected || focused || hovering;
  useEffect(() => {
    if (interacted && item?.kind === "media" && item.defer_load) requestThumbOnInteraction(item);
  }, [interacted, item]);

  const style = { left, top, width, height };
  if (!item) {
    return (
      <div className="tile" style={style} aria-busy="true">
        <div className="tile-frame skeleton" style={{ height: frame }} />
        <span className="tile-name skeleton skeleton-line" style={{ width: "60%", margin: "8px auto 0" }} />
      </div>
    );
  }
  const classes = ["tile", selected ? "selected" : "", focused ? "focused" : "", over ? "drop-over" : ""].join(" ");
  return (
    <div
      ref={ref}
      className={classes}
      style={style}
      role="gridcell"
      aria-label={item.name}
      aria-selected={selected}
      data-index={index}
      onPointerDown={(e) => {
        e.stopPropagation();
      }}
      {...events}
      onPointerMove={() => {
        if (!hoverPreviews || hovering || timer.current !== null) return;
        if (item.kind === "folder") void loadFolderPreview(item.id).catch(() => undefined);
        timer.current = window.setTimeout(() => {
          setAnchor(ref.current?.getBoundingClientRect() ?? null);
          setHovering(true);
        }, HOVER_DELAY_MS);
      }}
      onPointerLeave={() => {
        if (timer.current !== null) window.clearTimeout(timer.current);
        timer.current = null;
        setHovering(false);
      }}
    >
      <div className="tile-frame" style={{ height: frame }}>
        {item.kind === "folder" ? (
          <FolderMosaic item={item} />
        ) : hovering && item.type === "video" && item.status === "ok" ? (
          <ReelPlayer item={item} />
        ) : item.type === "zip" && item.status === "ok" && !item.defer_load ? (
          <ZipMosaic item={item} fallback={<Thumb item={item} />} />
        ) : (
          <Thumb item={item} />
        )}
        {item.kind === "media" && item.type === "video" && item.duration_ms !== null && (
          <span className="badge duration">{formatDuration(item.duration_ms)}</span>
        )}
        {item.kind === "media" && item.is_duplicate && (
          <span className="badge duplicate" title="Duplicate file" aria-hidden="true">
            2×
          </span>
        )}
        {item.kind === "media" && item.location !== "local" && (
          <span className="badge location" title={LOCATION_LABELS[item.location]} aria-label={LOCATION_LABELS[item.location]}>
            <LocationIcon location={item.location} />
          </span>
        )}
        {item.kind === "media" && item.status === "error" && (
          <span className="badge error" title={item.error ?? "Unreadable file"} aria-label={item.error ?? "Unreadable file"}>
            <AlertCircle size={12} strokeWidth={1.75} aria-hidden="true" />
          </span>
        )}
      </div>
      <div className="tile-name" title={item.name}>
        {item.important && <ImportantMark />}
        {item.name}
      </div>
      {hovering && item.kind === "folder" && anchor && <FolderPopover folderId={item.id} anchor={anchor} />}
      {hovering && item.kind === "media" && item.type === "zip" && anchor && (
        <ZipPopover mediaId={item.id} anchor={anchor} />
      )}
    </div>
  );
}

export const Tile = memo(TileImpl);

function Thumb({ item }: { item: MediaItem }) {
  if (item.has_thumb) return <img src={thumbUrl(item)} alt="" draggable={false} loading="lazy" />;
  const coming =
    item.status === "pending" ||
    (item.status === "ok" && !item.defer_load && (item.type === "image" || item.type === "video" || item.type === "pdf"));
  if (coming) return <div className="placeholder skeleton" aria-label="Loading preview" />;
  return <div className="placeholder">{item.ext}</div>;
}

function ReelPlayer({ item }: { item: MediaItem }) {
  const [info, setInfo] = useState<ReelInfo | null>(null);
  const [current, setCurrent] = useState(0);
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    let cancelled = false;
    let poll: number | null = null;
    const load = async () => {
      try {
        const next = await getJson<ReelInfo>(`/api/media/${String(item.id)}/reel-info`);
        if (cancelled) return;
        setInfo(next);
        if (next.status === "pending") poll = window.setTimeout(() => void load(), REEL_POLL_MS);
      } catch {
        if (!cancelled) setInfo(null);
      }
    };
    void load();
    return () => {
      cancelled = true;
      if (poll !== null) window.clearTimeout(poll);
    };
  }, [item.id]);

  if (info?.status === "source" && BROWSER_VIDEO.has(item.ext)) {
    return <video src={fileUrl(item.id)} muted autoPlay loop playsInline />;
  }
  if (info?.status !== "ready" || !info.clips || info.clips.length === 0) {
    return (
      <>
        <Thumb item={item} />
        {info?.status === "pending" && <span className="spinner" aria-label="Preparing preview" />}
      </>
    );
  }
  const clips = info.clips;
  const clipMs = clips[0]?.clip_ms ?? 1500;
  const duration = Math.max(1, info.duration_ms);
  return (
    <div
      style={{ position: "relative", width: "100%", height: "100%", display: "grid", placeItems: "center" }}
      onPointerMove={(e) => {
        const box = e.currentTarget.getBoundingClientRect();
        const fraction = (e.clientX - box.left) / Math.max(1, box.width);
        const target = Math.min(clips.length - 1, Math.max(0, Math.floor(fraction * clips.length)));
        if (target !== current && video.current) {
          video.current.currentTime = (target * clipMs) / 1000 + 0.01;
          setCurrent(target);
        }
      }}
    >
      <video
        ref={video}
        src={`/api/media/${String(item.id)}/reel`}
        muted
        autoPlay
        loop
        playsInline
        onTimeUpdate={(e) => {
          setCurrent(Math.min(clips.length - 1, Math.floor((e.currentTarget.currentTime * 1000) / clipMs)));
        }}
      />
      <div className="reel-bar">
        {clips.map((clip, i) => (
          <span
            key={clip.source_ms}
            className={i === current ? "current" : ""}
            style={{
              left: `${String((clip.source_ms / duration) * 100)}%`,
              width: `${String(Math.max(0.8, (clip.clip_ms / duration) * 100))}%`,
            }}
          />
        ))}
      </div>
    </div>
  );
}
