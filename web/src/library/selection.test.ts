import { describe, expect, it } from "vitest";
import { EMPTY, count, indicesInRect, isSelected, selectAll, selectOnly, selectRange, step, toggle } from "./selection";

describe("selection", () => {
  it("click selects one, ctrl-click toggles", () => {
    let sel = selectOnly("m:1", 0);
    expect(isSelected(sel, "m:1")).toBe(true);
    sel = toggle(sel, "m:2", 1);
    expect(count(sel, 10)).toBe(2);
    sel = toggle(sel, "m:1", 0);
    expect(isSelected(sel, "m:1")).toBe(false);
    expect(sel.anchor).toBe(0);
  });

  it("shift-click replaces with the range, ctrl-shift adds it", () => {
    const base = toggle(selectOnly("m:1", 0), "m:9", 8);
    const replaced = selectRange(base, ["m:3", "m:4"], false);
    expect([...replaced.keys]).toEqual(["m:3", "m:4"]);
    const added = selectRange(base, ["m:3", "m:4"], true);
    expect(count(added, 20)).toBe(4);
  });

  it("select all is stored as exceptions", () => {
    let sel = selectAll(EMPTY);
    expect(count(sel, 50_000)).toBe(50_000);
    expect(isSelected(sel, "m:123")).toBe(true);
    sel = toggle(sel, "m:123", 5);
    expect(isSelected(sel, "m:123")).toBe(false);
    expect(count(sel, 50_000)).toBe(49_999);
    sel = selectRange(sel, ["m:123", "m:124"], true);
    expect(count(sel, 50_000)).toBe(50_000);
  });

  it("arrow keys move by item and by row and stay in bounds", () => {
    expect(step(null, "right", 4, 10)).toBe(0);
    expect(step(5, "right", 4, 10)).toBe(6);
    expect(step(5, "down", 4, 10)).toBe(9);
    expect(step(7, "down", 4, 10)).toBe(7);
    expect(step(2, "up", 4, 10)).toBe(2);
    expect(step(0, "left", 4, 10)).toBe(0);
    expect(step(9, "right", 4, 10)).toBe(9);
    expect(step(3, "left", 4, 0)).toBeNull();
  });

  it("rubber band maps a rectangle to tile indices", () => {
    const layout = { columns: 4, tileWidth: 100, rowHeight: 120, total: 10 };
    expect(indicesInRect({ left: 50, top: 10, right: 150, bottom: 130 }, layout)).toEqual([0, 1, 4, 5]);
    expect(indicesInRect({ left: 250, top: 250, right: 1000, bottom: 1000 }, layout)).toEqual([]);
    expect(indicesInRect({ left: 0, top: 240, right: 399, bottom: 250 }, layout)).toEqual([8, 9]);
  });
});
