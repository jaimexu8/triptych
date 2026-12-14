import { Star } from "lucide-react";

export function ImportantMark() {
  return (
    <span className="important-mark" role="img" aria-label="Favorite" title="Favorite">
      <Star size={13} strokeWidth={1.75} fill="currentColor" aria-hidden="true" />
    </span>
  );
}
