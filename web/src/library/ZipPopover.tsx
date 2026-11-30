import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { getJson } from "../api";
import { formatBytes, formatCount } from "./format";

interface ZipPreviewData {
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

export function ZipPopover({ mediaId, anchor }: { mediaId: number; anchor: DOMRect }) {
  const [preview, setPreview] = useState<ZipPreviewData | null>(null);

  useEffect(() => {
    let cancelled = false;
    getJson<ZipPreviewData>(`/api/zip/${String(mediaId)}/preview`)
      .then((p) => {
        if (!cancelled) setPreview(p);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [mediaId]);

  if (!preview) return null;
  const roomRight = window.innerWidth - anchor.right > WIDTH + 12;
  const left = roomRight ? anchor.right + 8 : Math.max(8, anchor.left - WIDTH - 8);
  const top = Math.min(Math.max(8, anchor.top), window.innerHeight - 380);

  const parts: string[] = [];
  const { image, video, other } = preview.counts;
  if (image) parts.push(`${formatCount(image)} image${image === 1 ? "" : "s"}`);
  if (video) parts.push(`${formatCount(video)} video${video === 1 ? "" : "s"}`);
  if (other) parts.push(`${formatCount(other)} file${other === 1 ? "" : "s"}`);
  const summary = parts.length > 0 ? `${parts.join(", ")} · ${formatBytes(preview.total_bytes)}` : "Empty archive";

  return createPortal(
    <div className="popover zip-popover" style={{ left, top }} role="tooltip">
      <div className="popover-grid">
        {Array.from({ length: 9 }, (_, i) => {
          const sample = preview.samples[i];
          return (
            <div key={i}>
              {sample ? (
                <img
                  src={`/api/zip/${String(mediaId)}/entry/thumb?entry=${encodeURIComponent(sample)}`}
                  alt=""
                  loading="lazy"
                />
              ) : null}
            </div>
          );
        })}
      </div>
      <p>{summary}</p>
    </div>,
    document.body,
  );
}
