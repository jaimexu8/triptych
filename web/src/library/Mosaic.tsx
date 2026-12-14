import { useEffect, useState } from "react";
import { Play } from "lucide-react";
import { loadFolderPreview } from "./FolderPopover";
import { thumbUrl } from "./media";
import type { FolderItem, FolderPreview, MediaItem } from "./types";
import { loadZipPreview, type ZipPreviewData, zipEntryThumbUrl } from "./ZipPopover";

export const MOSAIC_SIZE = 4;

export function pickMosaic<T>(items: readonly T[]): T[] | null {
  if (items.length < MOSAIC_SIZE) return null;
  return Array.from({ length: MOSAIC_SIZE }, (_, i) => items[Math.round((i * (items.length - 1)) / (MOSAIC_SIZE - 1))] as T);
}

interface Cell {
  key: string;
  src: string;
  video: boolean;
}

function MosaicGrid({ cells, kind }: { cells: Cell[]; kind: "folder" | "zip" }) {
  return (
    <div className={`mosaic ${kind}`} data-testid="mosaic">
      {cells.map((c) => (
        <div key={c.key} className="mosaic-cell">
          <img src={c.src} alt="" draggable={false} loading="lazy" />
          {c.video && (
            <span className="mosaic-video" role="img" aria-label="Video">
              <Play size={10} strokeWidth={1.5} fill="currentColor" aria-hidden="true" />
            </span>
          )}
        </div>
      ))}
      <span className="mosaic-badge" aria-hidden="true">
        {kind === "folder" ? <span className="folder-glyph" /> : "ZIP"}
      </span>
    </div>
  );
}

function usePreview<T>(load: (id: number) => Promise<T>, id: number, refresh: unknown): T | null {
  const [preview, setPreview] = useState<{ id: number; value: T } | null>(null);
  useEffect(() => {
    let cancelled = false;
    load(id)
      .then((value) => {
        if (!cancelled) setPreview({ id, value });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [load, id, refresh]);
  return preview?.id === id ? preview.value : null;
}

function folderCells(preview: FolderPreview | null): Cell[] | null {
  if (!preview || preview.counts.image + preview.counts.video < MOSAIC_SIZE) return null;
  const picked = pickMosaic(preview.samples.filter((m) => m.has_thumb));
  return picked?.map((m) => ({ key: m.key, src: thumbUrl(m), video: m.type === "video" })) ?? null;
}

export function FolderMosaic({ item }: { item: FolderItem }) {
  const preview = usePreview(loadFolderPreview, item.id, item);
  const cells = folderCells(preview);
  return cells ? <MosaicGrid cells={cells} kind="folder" /> : <div className="folder-glyph" />;
}

function zipCells(mediaId: number, preview: ZipPreviewData | null): Cell[] | null {
  const picked = preview ? pickMosaic(preview.samples) : null;
  return picked?.map((entry) => ({ key: entry, src: zipEntryThumbUrl(mediaId, entry), video: false })) ?? null;
}

export function ZipMosaic({ item, fallback }: { item: MediaItem; fallback: React.ReactNode }) {
  const preview = usePreview(loadZipPreview, item.id, item);
  const cells = zipCells(item.id, preview);
  return cells ? <MosaicGrid cells={cells} kind="zip" /> : fallback;
}
