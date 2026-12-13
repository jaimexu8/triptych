import { useEffect, useRef, useState } from "react";
import { pdfPageUrl } from "./media";
import type { PdfPage } from "./types";

export function PdfPages({
  mediaId,
  pages,
  width,
  onFirstPage,
}: {
  mediaId: number;
  pages: PdfPage[];
  width?: number | undefined;
  onFirstPage?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [measured, setMeasured] = useState<number | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setMeasured(entry.contentRect.width);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);

  return (
    <div ref={ref} className="pdf-pages" style={width === undefined ? undefined : { width }} aria-label="Pdf pages">
      {pages.map((page, i) => (
        <div key={i} className="pdf-page" style={{ aspectRatio: `${String(page.w)} / ${String(page.h)}` }}>
          {measured !== null && measured > 0 && (
            <img
              src={pdfPageUrl(mediaId, i + 1, measured, window.devicePixelRatio || 1)}
              alt={`Page ${String(i + 1)}`}
              loading={i === 0 ? "eager" : "lazy"}
              draggable={false}
              onLoad={i === 0 ? onFirstPage : undefined}
              onError={i === 0 ? onFirstPage : undefined}
            />
          )}
        </div>
      ))}
    </div>
  );
}
