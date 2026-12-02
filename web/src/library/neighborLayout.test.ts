import { describe, expect, it } from "vitest";
import { fitContain, layoutNeighbors, NEIGHBOR_GAP } from "./neighborLayout";

const stage = { w: 1600, h: 800 };
const wide = { w: 2000, h: 800 };

describe("fitContain", () => {
  it("scales down to fit without upscaling", () => {
    expect(fitContain({ w: 4000, h: 2000 }, stage)).toEqual({ w: 1600, h: 800 });
    expect(fitContain({ w: 3000, h: 4000 }, stage)).toEqual({ w: 600, h: 800 });
    expect(fitContain({ w: 300, h: 200 }, stage)).toEqual({ w: 300, h: 200 });
  });
});

describe("layoutNeighbors", () => {
  it("shows portrait neighbors at the same height without shrinking the current media", () => {
    const portrait = { w: 3000, h: 4000 };
    const layout = layoutNeighbors(wide, portrait, portrait, { w: 2000, h: 4000 });
    expect(layout.current).toEqual({ w: 600, h: 800 });
    expect(layout.prev).toEqual({ w: 600, h: 800 });
    expect(layout.next).toEqual({ w: 400, h: 800 });
  });

  it("hides a neighbor that would not fit beside the current media", () => {
    const layout = layoutNeighbors(wide, { w: 3000, h: 4000 }, { w: 4000, h: 2000 }, { w: 3000, h: 4000 });
    expect(layout.prev).toBeNull();
    expect(layout.next).toEqual({ w: 600, h: 800 });
  });

  it("shows nothing beside media that fills the width", () => {
    const layout = layoutNeighbors(stage, { w: 4000, h: 2000 }, { w: 100, h: 2000 }, null);
    expect(layout.current).toEqual({ w: 1600, h: 800 });
    expect(layout.prev).toBeNull();
    expect(layout.next).toBeNull();
  });

  it("requires room for the gap", () => {
    const current = { w: 1000, h: 800 };
    const exact = { w: 300 - NEIGHBOR_GAP, h: 800 };
    expect(layoutNeighbors(stage, current, exact, null).prev).toEqual(exact);
    expect(layoutNeighbors(stage, current, { w: 300, h: 800 }, null).prev).toBeNull();
  });
});
