import { describe, expect, it } from "vitest";
import { fitContain, layoutNeighbors, MAX_NEIGHBOR_CROP, NEIGHBOR_GAP, pickNeighbor } from "./neighborLayout";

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
    expect(layout.prev).toEqual({ box: { w: 600, h: 800 }, crop: false });
    expect(layout.next).toEqual({ box: { w: 400, h: 800 }, crop: false });
  });

  it("crops a neighbor within the 20% budget instead of hiding it", () => {
    const current = { w: 1000, h: 800 };
    const shown = fitContain(current, stage);
    const room = (stage.w - shown.w) / 2;
    const ideal = room; // would need full room without gap → needs crop of gap/ideal
    const neighbor = { w: ideal + NEIGHBOR_GAP, h: 800 };
    const layout = layoutNeighbors(stage, current, neighbor, null);
    expect(layout.prev).not.toBeNull();
    if (!layout.prev) throw new Error("expected prev neighbor");
    expect(layout.prev.crop).toBe(true);
    expect(layout.prev.box.w / (ideal + NEIGHBOR_GAP)).toBeGreaterThanOrEqual(1 - MAX_NEIGHBOR_CROP);
  });

  it("hides a neighbor that would need more than 20% crop", () => {
    const layout = layoutNeighbors(wide, { w: 3000, h: 4000 }, { w: 8000, h: 2000 }, { w: 3000, h: 4000 });
    expect(layout.prev).toBeNull();
    expect(layout.next).toEqual({ box: { w: 600, h: 800 }, crop: false });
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
    expect(layoutNeighbors(stage, current, exact, null).prev).toEqual({ box: exact, crop: false });
    // 300 wide needs full room of 300; with gap that exceeds room → crop or hide
    const tight = layoutNeighbors(stage, current, { w: 300, h: 800 }, null).prev;
    expect(tight === null || tight.crop).toBe(true);
  });
});

describe("pickNeighbor", () => {
  it("returns the first candidate that fits when skipFit is off", () => {
    const room = 200;
    const tooWide = { w: 2000, h: 800 };
    const ok = { w: 100, h: 800 };
    expect(pickNeighbor([tooWide, ok], 800, room, false)).toBeNull();
    expect(pickNeighbor([ok, tooWide], 800, room, false)?.index).toBe(0);
  });

  it("walks candidates when skipFit is on", () => {
    const room = 200;
    const tooWide = { w: 2000, h: 800 };
    const ok = { w: 100, h: 800 };
    expect(pickNeighbor([tooWide, ok], 800, room, true)?.index).toBe(1);
  });
});
