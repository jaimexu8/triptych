import { describe, expect, it, vi } from "vitest";

vi.mock("../api", () => ({ getJson: vi.fn(), send: vi.fn(() => Promise.resolve()) }));

import { pickMosaic } from "./Mosaic";

describe("pickMosaic", () => {
  it("needs at least four items", () => {
    expect(pickMosaic([1, 2, 3])).toBeNull();
  });

  it("picks four evenly spaced items including both ends", () => {
    expect(pickMosaic([0, 1, 2, 3])).toEqual([0, 1, 2, 3]);
    expect(pickMosaic([0, 1, 2, 3, 4, 5, 6, 7, 8])).toEqual([0, 3, 5, 8]);
    expect(pickMosaic(Array.from({ length: 100 }, (_, i) => i))).toEqual([0, 33, 66, 99]);
  });
});
