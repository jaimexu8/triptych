import { describe, expect, it } from "vitest";
import rawFixture from "../../../tests/fixtures/panel_orientation.json";
import {
  displayToSource,
  flipHorizontal,
  flipVertical,
  panelMediaStyle,
  rotateClockwise,
  rotateCounterClockwise,
  sourceToDisplay,
  type Orientation,
} from "./panelFraming";
import type { Rotation } from "./types";

interface FixtureCase {
  rotation: Rotation;
  mirror: boolean;
  points: { source: [number, number]; display: [number, number] }[];
}

const fixture = rawFixture as { cases: FixtureCase[] };
const upright: Orientation = { rotation: 0, mirror: false };
const all: Orientation[] = fixture.cases.map(({ rotation, mirror }) => ({ rotation, mirror }));

function apply(o: Orientation, p: [number, number]): [number, number] {
  const d = sourceToDisplay({ x: p[0], y: p[1] }, o);
  return [d.x, d.y];
}

describe("panel orientation", () => {
  it("maps source points to the same display points as the exporter (tests/fixtures/panel_orientation.json)", () => {
    for (const c of fixture.cases) {
      for (const { source, display } of c.points) {
        expect(apply(c, source)).toEqual(display);
        const back = displayToSource({ x: display[0], y: display[1] }, c);
        expect([back.x, back.y]).toEqual(source);
      }
    }
  });

  it("rotates in quarter turns and comes back after four", () => {
    let o = upright;
    const seen: Rotation[] = [];
    for (let i = 0; i < 4; i++) {
      o = rotateClockwise(o);
      seen.push(o.rotation);
    }
    expect(seen).toEqual([90, 180, 270, 0]);
    expect(rotateCounterClockwise(upright)).toEqual({ rotation: 270, mirror: false });
  });

  it("flips what is on screen, whatever the current rotation", () => {
    const probe: [number, number] = [0.2, 0.3];
    for (const o of all) {
      const [x, y] = apply(o, probe);
      const [hx, hy] = apply(flipHorizontal(o), probe);
      expect([hx, hy].map((v) => v.toFixed(6))).toEqual([1 - x, y].map((v) => v.toFixed(6)));
      const [vx, vy] = apply(flipVertical(o), probe);
      expect([vx, vy].map((v) => v.toFixed(6))).toEqual([x, 1 - y].map((v) => v.toFixed(6)));
      expect(flipHorizontal(flipHorizontal(o))).toEqual(o);
      expect(flipVertical(flipVertical(o))).toEqual(o);
    }
  });
});

describe("panelMediaStyle", () => {
  const base = { fit: null, focal_x: 0.5, focal_y: 0.5, rotation: 0 as Rotation, mirror: false, zoom: 1 };

  it("leaves an upright, unzoomed panel filling its box", () => {
    expect(panelMediaStyle(base, "cover")).toMatchObject({
      width: "100%",
      height: "100%",
      objectFit: "cover",
      transform: "translate(-50%, -50%)",
    });
  });

  it("swaps the box for quarter turns so the rotated media still fills the panel", () => {
    expect(panelMediaStyle({ ...base, rotation: 90, mirror: true }, "contain")).toMatchObject({
      width: "100cqh",
      height: "100cqw",
      objectFit: "contain",
      transform: "translate(-50%, -50%) rotate(90deg) scaleX(-1)",
    });
  });

  it("zooms around the focal point", () => {
    const { transform } = panelMediaStyle({ ...base, focal_x: 1, focal_y: 0, zoom: 2 }, "cover");
    expect(transform).toBe("translate(-50%, -50%) translate(50%, -50%) scale(2) translate(calc(-1 * 50%), calc(-1 * -50%))");
  });
});
