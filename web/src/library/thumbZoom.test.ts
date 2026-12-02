import { describe, expect, it } from "vitest";
import { THUMB_MAX, THUMB_MIN, zoomThumb } from "./thumbZoom";

describe("zoomThumb", () => {
  it("steps to the next size in either direction", () => {
    expect(zoomThumb(180, "in")).toBe(220);
    expect(zoomThumb(180, "out")).toBe(144);
  });

  it("snaps sizes between steps onto the step grid", () => {
    expect(zoomThumb(200, "in")).toBe(220);
    expect(zoomThumb(200, "out")).toBe(180);
  });

  it("stops at the ends", () => {
    expect(zoomThumb(THUMB_MAX, "in")).toBe(400);
    expect(zoomThumb(THUMB_MIN, "out")).toBe(96);
  });
});
