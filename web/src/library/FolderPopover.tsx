import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { getJson } from "../api";
import { formatBytes, formatCount } from "./format";
import { requestThumbs, thumbUrl } from "./media";
import type { FolderPreview } from "./types";

const WIDTH = 300;
const CACHE_MS = 30_000;

const cache = new Map<number, { at: number; preview: Promise<FolderPreview> }>();

export function loadFolderPreview(folderId: number, now: number = Date.now()): Promise<FolderPreview> {
  const hit = cache.get(folderId);
  if (hit && now - hit.at < CACHE_MS) return hit.preview;
  const preview = getJson<FolderPreview>(`/api/folders/${String(folderId)}/preview`);
  cache.set(folderId, { at: now, preview });
  preview.then(
    (p) => {
      if (p.samples.some((m) => !m.has_thumb)) {
        cache.delete(folderId);
        requestThumbs(p.samples);
      }
    },
    () => cache.delete(folderId),
  );
  return preview;
}

export function previewSummary(preview: FolderPreview): string {
  const parts: string[] = [];
  const { image, video, zip, pdf } = preview.counts;
  if (image) parts.push(`${formatCount(image)} image${image === 1 ? "" : "s"}`);
  if (video) parts.push(`${formatCount(video)} video${video === 1 ? "" : "s"}`);
  if (zip) parts.push(`${formatCount(zip)} zip${zip === 1 ? "" : "s"}`);
  if (pdf) parts.push(`${formatCount(pdf)} pdf${pdf === 1 ? "" : "s"}`);
  if (preview.folders) parts.push(`${formatCount(preview.folders)} folder${preview.folders === 1 ? "" : "s"}`);
  if (parts.length === 0) return "Empty";
  return `${parts.join(", ")} · ${formatBytes(preview.bytes)}`;
}

export function FolderPopover({ folderId, anchor }: { folderId: number; anchor: DOMRect }) {
  const [preview, setPreview] = useState<FolderPreview | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadFolderPreview(folderId)
      .then((p) => {
        if (!cancelled) setPreview(p);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [folderId]);

  const roomRight = window.innerWidth - anchor.right > WIDTH + 12;
  const left = roomRight ? anchor.right + 8 : Math.max(8, anchor.left - WIDTH - 8);
  const top = Math.min(Math.max(8, anchor.top), window.innerHeight - 380);
  return createPortal(
    <div className="popover" style={{ left, top }} role="tooltip">
      <div className="popover-grid">
        {Array.from({ length: 9 }, (_, i) => {
          if (!preview) return <div key={i} className="skeleton" />;
          const sample = preview.samples[i];
          return <div key={i}>{sample?.has_thumb ? <img src={thumbUrl(sample)} alt="" /> : null}</div>;
        })}
      </div>
      <p>
        {preview ? previewSummary(preview) : <span className="skeleton skeleton-line" style={{ width: "50%" }} />}
        {preview && preview.more > 0 ? ` · +${formatCount(preview.more)} more` : ""}
      </p>
    </div>,
    document.body,
  );
}
