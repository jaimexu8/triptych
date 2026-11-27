import { useEffect, useRef, useState } from "react";
import { getJson, send, toQuery } from "../api";
import { markActive } from "../activity";
import { previewSummary } from "./FolderPopover";
import { formatBytes, formatDate, formatDuration } from "./format";
import { BROWSER_IMAGE, fileUrl, thumbUrl } from "./media";
import type { PagedList } from "./pagedList";
import type { BrowsePage, FolderPreview, Item, MediaInfo, MediaItem } from "./types";

interface Props {
  list: PagedList;
  index: number;
  showInfo: boolean;
  loop: boolean;
  muted: boolean;
  onVideo: (video: HTMLVideoElement | null) => void;
}

export function mediaSource(info: MediaInfo): string {
  const id = String(info.id);
  if (info.view === "display") return `/api/media/${id}/display`;
  if (info.view === "stream") return `/api/media/${id}/stream`;
  return fileUrl(info.id);
}

function prefetch(item: Item | undefined): void {
  if (item?.kind === "media" && item.type === "image" && BROWSER_IMAGE.has(item.ext)) {
    new Image().src = fileUrl(item.id);
  }
}

export function FocusView({ list, index, showInfo, loop, muted, onVideo }: Props) {
  const item = list.item(index);

  useEffect(() => {
    if (!item) list.ensure(index, index);
    prefetch(list.item(index + 1));
    prefetch(list.item(index - 1));
  }, [list, index, item]);

  if (!item) return <div className="focus" />;
  return (
    <div className="focus">
      {item.kind === "folder" ? (
        <FolderSheet key={item.key} folderId={item.id} name={item.name} />
      ) : (
        <MediaStage key={item.key} item={item} showInfo={showInfo} loop={loop} muted={muted} onVideo={onVideo} />
      )}
    </div>
  );
}

function MediaStage({
  item,
  showInfo,
  loop,
  muted,
  onVideo,
}: {
  item: MediaItem;
  showInfo: boolean;
  loop: boolean;
  muted: boolean;
  onVideo: (video: HTMLVideoElement | null) => void;
}) {
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [failed, setFailed] = useState(false);
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    let cancelled = false;
    getJson<MediaInfo>(`/api/media/${String(item.id)}`)
      .then((loaded) => {
        if (!cancelled) setInfo(loaded);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    void send("POST", `/api/media/${String(item.id)}/opened`).catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [item.id]);

  useEffect(() => {
    onVideo(video.current);
    return () => {
      onVideo(null);
    };
  }, [info, onVideo]);

  let stage: React.ReactNode = null;
  if (failed || item.status === "error") {
    stage = <p className="muted">{item.error ?? "This file can't be shown."}</p>;
  } else if (info?.view === "image" || info?.view === "display") {
    stage = <img src={mediaSource(info)} alt={info.name} />;
  } else if (info?.view === "video" || info?.view === "stream") {
    stage = (
      <video
        ref={video}
        src={mediaSource(info)}
        controls
        autoPlay
        loop={loop}
        muted={muted}
        playsInline
        poster={item.has_thumb ? thumbUrl(item) : undefined}
        onTimeUpdate={markActive}
      />
    );
  } else if (info) {
    stage = (
      <div className="placeholder" style={{ width: 240 }}>
        {info.type === "zip" ? "Zip archive" : info.ext}
      </div>
    );
  }

  return (
    <>
      <div className="focus-stage">{stage}</div>
      {showInfo && info && <InfoPanel info={info} />}
    </>
  );
}

function InfoPanel({ info }: { info: MediaInfo }) {
  const rows: [string, string][] = [
    ["Path", info.path],
    ["Type", `${info.type} (${info.ext})`],
  ];
  if (info.width && info.height) rows.push(["Dimensions", `${String(info.width)} × ${String(info.height)}`]);
  if (info.duration_ms !== null) rows.push(["Duration", formatDuration(info.duration_ms)]);
  rows.push(["Size", formatBytes(info.size_bytes)]);
  if (info.taken_at !== null) rows.push(["Taken", formatDate(info.taken_at)]);
  rows.push(["Modified", formatDate(info.mtime)]);
  if (info.camera) rows.push(["Camera", info.camera]);
  if (info.error) rows.push(["Problem", info.error]);
  return (
    <aside className="focus-info" aria-label="File info">
      <h2>{info.name}</h2>
      <dl>
        {rows.map(([k, v]) => (
          <div key={k} style={{ display: "contents" }}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
        <dt>Tags</dt>
        <dd>{info.tags.length ? info.tags.join(", ") : "No tags"}</dd>
      </dl>
    </aside>
  );
}

const SHEET_LIMIT = 300;

function FolderSheet({ folderId, name }: { folderId: number; name: string }) {
  const [preview, setPreview] = useState<FolderPreview | null>(null);
  const [items, setItems] = useState<MediaItem[]>([]);

  useEffect(() => {
    let cancelled = false;
    void getJson<FolderPreview>(`/api/folders/${String(folderId)}/preview`).then((p) => {
      if (!cancelled) setPreview(p);
    });
    const query = toQuery({ view: "folder", folder_id: folderId, flat: true, limit: SHEET_LIMIT });
    void getJson<BrowsePage>(`/api/browse?${query}`).then((page) => {
      if (!cancelled) setItems(page.items.filter((i): i is MediaItem => i.kind === "media"));
    });
    return () => {
      cancelled = true;
    };
  }, [folderId]);

  return (
    <div className="focus-stage">
      <div className="contact-sheet">
        <div className="sheet-head" style={{ aspectRatio: "auto", display: "block" }}>
          <strong>{name}</strong> {preview ? `· ${previewSummary(preview)}` : ""}
          {preview && preview.total > SHEET_LIMIT ? ` · showing ${String(SHEET_LIMIT)}` : ""}
        </div>
        {items.map((m) => (
          <div key={m.key}>{m.has_thumb ? <img src={thumbUrl(m)} alt="" /> : <span className="muted">{m.ext}</span>}</div>
        ))}
      </div>
    </div>
  );
}
