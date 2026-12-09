import { useEffect, useRef, type CSSProperties } from "react";
import { videoPlaybackUrl } from "./media";

interface Props {
  mediaId: number;
  ext: string;
  time: number;
  className?: string;
  style?: CSSProperties;
}

export function FrameVideo({ mediaId, ext, time, className, style }: Props) {
  const ref = useRef<HTMLVideoElement>(null);
  const wanted = useRef(time);

  useEffect(() => {
    wanted.current = time;
    const vid = ref.current;
    if (!vid || vid.readyState < 1 || vid.seeking) return;
    if (Math.abs(vid.currentTime - time) > 0.01) vid.currentTime = time;
  }, [time]);

  const catchUp = () => {
    const vid = ref.current;
    if (vid && Math.abs(vid.currentTime - wanted.current) > 0.01) vid.currentTime = wanted.current;
  };

  return (
    <video
      ref={ref}
      className={className}
      style={style}
      src={videoPlaybackUrl(mediaId, ext)}
      muted
      playsInline
      preload="auto"
      onLoadedMetadata={catchUp}
      onSeeked={catchUp}
    />
  );
}
