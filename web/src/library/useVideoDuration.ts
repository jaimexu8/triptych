import { useEffect, useState } from "react";
import { videoPlaybackUrl } from "./media";

const known = new Map<number, number>();

export function useVideoDuration(
  mediaId: number | null,
  serverDuration: number | null,
  ext: string | null = null,
): number | null {
  const [read, setRead] = useState<{ mediaId: number; seconds: number } | null>(null);

  useEffect(() => {
    if (mediaId === null || serverDuration !== null || known.has(mediaId)) return;
    const probe = document.createElement("video");
    probe.preload = "metadata";
    probe.muted = true;
    const onMeta = () => {
      if (Number.isFinite(probe.duration) && probe.duration > 0) {
        known.set(mediaId, probe.duration);
        setRead({ mediaId, seconds: probe.duration });
      }
    };
    probe.addEventListener("loadedmetadata", onMeta);
    probe.src = videoPlaybackUrl(mediaId, ext ?? "");
    return () => {
      probe.removeEventListener("loadedmetadata", onMeta);
      probe.removeAttribute("src");
      probe.load();
    };
  }, [mediaId, serverDuration, ext]);

  if (mediaId === null) return null;
  if (serverDuration !== null) return serverDuration;
  return known.get(mediaId) ?? (read?.mediaId === mediaId ? read.seconds : null);
}
