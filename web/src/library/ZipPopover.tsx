import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { getJson } from "../api";
import { formatBytes, formatCount } from "./format";

export interface ZipPreviewData {
  counts: {
    image: number;
    video: number;
    other: number;
  };
  total: number;
  total_bytes: number;
  samples: string[];
}

const WIDTH = 300;
const CACHE_MS = 30_000;

const cache = new Map<number, { at: number; preview: Promise<ZipPreviewData> }>();

export function loadZipPreview(mediaId: number, now: number = Date.now()): Promise<ZipPreviewData> {
  const hit = cache.get(mediaId);
  if (hit && now - hit.at < CACHE_MS) return hit.preview;
  const preview = getJson<ZipPreviewData>(`/api/zip/${String(mediaId)}/preview`);
  cache.set(mediaId, { at: now, preview });
  preview.catch(() => cache.delete(mediaId));
  return preview;
}

export function zipEntryThumbUrl(mediaId: number, entry: string): string {
  return `/api/zip/${String(mediaId)}/entry/thumb?entry=${encodeURIComponent(entry)}`;
}

function zipSummary(preview: ZipPreviewData): string {
  const parts: string[] = [];
  const { image, video, other } = preview.counts;
  if (image) parts.push(`${formatCount(image)} image${image === 1 ? "" : "s"}`);
  if (video) parts.push(`${formatCount(video)} video${video === 1 ? "" : "s"}`);
  if (other) parts.push(`${formatCount(other)} file${other === 1 ? "" : "s"}`);
  return parts.length > 0 ? `${parts.join(", ")} · ${formatBytes(preview.total_bytes)}` : "Empty archive";
}

export function ZipPopover({ mediaId, anchor }: { mediaId: number; anchor: DOMRect }) {
  const [preview, setPreview] = useState<ZipPreviewData | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadZipPreview(mediaId)
      .then((p) => {
        if (!cancelled) setPreview(p);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [mediaId]);

  const roomRight = window.innerWidth - anchor.right > WIDTH + 12;
  const left = roomRight ? anchor.right + 8 : Math.max(8, anchor.left - WIDTH - 8);
  const top = Math.min(Math.max(8, anchor.top), window.innerHeight - 380);

  const summary = preview ? zipSummary(preview) : null;

  return createPortal(
    <div className="popover zip-popover" style={{ left, top }} role="tooltip">
      <div className="popover-grid">
        {Array.from({ length: 9 }, (_, i) => {
          if (!preview) return <div key={i} className="skeleton" />;
          const sample = preview.samples[i];
          return (
            <div key={i}>
              {sample ? (
                <img src={zipEntryThumbUrl(mediaId, sample)} alt="" loading="lazy" />
              ) : null}
            </div>
          );
        })}
      </div>
      <p>{summary ?? <span className="skeleton skeleton-line" style={{ width: "50%" }} />}</p>
    </div>,
    document.body,
  );
}
