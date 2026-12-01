import { describe, expect, it } from "vitest";
import { previewSummary } from "./FolderPopover";
import type { FolderPreview } from "./types";

function makePreview(overrides: Partial<FolderPreview> = {}): FolderPreview {
  return {
    samples: [],
    more: 0,
    counts: { image: 0, video: 0, zip: 0, other: 0 },
    folders: 0,
    bytes: 0,
    total: 0,
    ...overrides,
  };
}

describe("previewSummary", () => {
  it("returns Empty when there are no supported items or folders", () => {
    expect(previewSummary(makePreview())).toBe("Empty");
    expect(previewSummary(makePreview({ counts: { image: 0, video: 0, zip: 0, other: 5 }, bytes: 2048 }))).toBe("Empty");
  });

  it("formats singular counts", () => {
    expect(
      previewSummary(
        makePreview({
          counts: { image: 1, video: 1, zip: 1, other: 0 },
          folders: 1,
          bytes: 512,
        }),
      ),
    ).toBe("1 image, 1 video, 1 zip, 1 folder · 512 B");
  });

  it("formats plural counts, omits zeros, and includes formatted size", () => {
    expect(
      previewSummary(
        makePreview({
          counts: { image: 1200, video: 0, zip: 2, other: 0 },
          folders: 3,
          bytes: 1_500_000,
        }),
      ),
    ).toBe("1,200 images, 2 zips, 3 folders · 1.5 MB");
  });
});
