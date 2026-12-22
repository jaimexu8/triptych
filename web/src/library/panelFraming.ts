import type { CSSProperties } from "react";
import type { ProjectPanel, Rotation } from "./types";

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 5;

export interface Orientation {
  rotation: Rotation;
  mirror: boolean;
}

export interface Point {
  x: number;
  y: number;
}

type Framing = Orientation & Pick<ProjectPanel, "fit" | "focal_x" | "focal_y" | "zoom">;

function turn(rotation: number): Rotation {
  return ((((rotation % 360) + 360) % 360) as Rotation);
}

export function rotateClockwise({ rotation, mirror }: Orientation): Orientation {
  return { rotation: turn(rotation + 90), mirror };
}

export function rotateCounterClockwise({ rotation, mirror }: Orientation): Orientation {
  return { rotation: turn(rotation - 90), mirror };
}

export function flipHorizontal({ rotation, mirror }: Orientation): Orientation {
  return { rotation: turn(-rotation), mirror: !mirror };
}

export function flipVertical({ rotation, mirror }: Orientation): Orientation {
  return { rotation: turn(180 - rotation), mirror: !mirror };
}

export function isQuarterTurn(rotation: Rotation): boolean {
  return rotation === 90 || rotation === 270;
}

export function sourceToDisplay(point: Point, { rotation, mirror }: Orientation): Point {
  const x = mirror ? 1 - point.x : point.x;
  const { y } = point;
  if (rotation === 90) return { x: 1 - y, y: x };
  if (rotation === 180) return { x: 1 - x, y: 1 - y };
  if (rotation === 270) return { x: y, y: 1 - x };
  return { x, y };
}

export function displayToSource(point: Point, { rotation, mirror }: Orientation): Point {
  let { x, y } = point;
  if (rotation === 90) [x, y] = [y, 1 - x];
  else if (rotation === 180) [x, y] = [1 - x, 1 - y];
  else if (rotation === 270) [x, y] = [1 - y, x];
  return { x: mirror ? 1 - x : x, y };
}

export function orientationTransform({ rotation, mirror }: Orientation): string {
  return ["translate(-50%, -50%)", rotation ? `rotate(${String(rotation)}deg)` : "", mirror ? "scaleX(-1)" : ""]
    .filter(Boolean)
    .join(" ");
}

export function orientedBoxSize(rotation: Rotation): Pick<CSSProperties, "width" | "height"> {
  return isQuarterTurn(rotation) ? { width: "100cqh", height: "100cqw" } : { width: "100%", height: "100%" };
}

export function panelMediaStyle(panel: Framing, defaultFit: "cover" | "contain"): CSSProperties {
  const style: CSSProperties = {
    ...orientedBoxSize(panel.rotation),
    objectFit: panel.fit ?? defaultFit,
    objectPosition: `${String(panel.focal_x * 100)}% ${String(panel.focal_y * 100)}%`,
  };
  const transforms = [orientationTransform(panel)];
  if (panel.zoom > MIN_ZOOM) {
    const dx = `${String((panel.focal_x - 0.5) * 100)}%`;
    const dy = `${String((panel.focal_y - 0.5) * 100)}%`;
    transforms.push(`translate(${dx}, ${dy}) scale(${String(panel.zoom)}) translate(calc(-1 * ${dx}), calc(-1 * ${dy}))`);
  }
  style.transform = transforms.join(" ");
  return style;
}
