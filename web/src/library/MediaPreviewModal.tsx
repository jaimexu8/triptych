import { useEffect, useState } from "react";
import { getJson } from "../api";
import { mediaSource } from "./FocusView";
import { Loading } from "./Loading";
import { Modal } from "./Modal";
import type { MediaInfo } from "./types";

export function MediaPreviewModal({ mediaId, onClose }: { mediaId: number; onClose: () => void }) {
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getJson<MediaInfo>(`/api/media/${String(mediaId)}`)
      .then((loaded) => {
        if (!cancelled) setInfo(loaded);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [mediaId]);

  let body: React.ReactNode;
  if (failed) body = <p className="muted">This file can't be shown.</p>;
  else if (!info) body = <Loading label="Loading…" />;
  else if (info.view === "video" || info.view === "stream") {
    body = <video src={mediaSource(info)} controls autoPlay playsInline aria-label={info.name} />;
  } else if (info.view === "image" || info.view === "display") {
    body = <img src={mediaSource(info)} alt={info.name} />;
  } else {
    body = <p className="muted">This file can't be previewed.</p>;
  }

  return (
    <Modal title={info?.name ?? "Preview"} onClose={onClose} fill>
      <div className="media-preview">{body}</div>
    </Modal>
  );
}
