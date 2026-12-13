import { describe, expect, it, vi } from "vitest";
import type { FolderPreview, MediaItem } from "./types";

vi.mock("../api", () => ({ getJson: vi.fn(), send: vi.fn(() => Promise.resolve()) }));

import { getJson } from "../api";
import { loadFolderPreview, previewSummary } from "./FolderPopover";

const mockedGetJson = vi.mocked(getJson);

function makePreview(overrides: Partial<FolderPreview> = {}): FolderPreview {
  return {
    samples: [],
    more: 0,
    counts: { image: 0, video: 0, zip: 0, pdf: 0, other: 0 },
    folders: 0,
    bytes: 0,
    total: 0,
    ...overrides,
  };
}

describe("previewSummary", () => {
  it("returns Empty when there are no supported items or folders", () => {
    expect(previewSummary(makePreview())).toBe("Empty");
    expect(previewSummary(makePreview({ counts: { image: 0, video: 0, zip: 0, pdf: 0, other: 5 }, bytes: 2048 }))).toBe("Empty");
  });

  it("formats singular counts", () => {
    expect(
      previewSummary(
        makePreview({
          counts: { image: 1, video: 1, zip: 1, pdf: 1, other: 0 },
          folders: 1,
          bytes: 512,
        }),
      ),
    ).toBe("1 image, 1 video, 1 zip, 1 pdf, 1 folder · 512 B");
  });

  it("formats plural counts, omits zeros, and includes formatted size", () => {
    expect(
      previewSummary(
        makePreview({
          counts: { image: 1200, video: 0, zip: 2, pdf: 0, other: 0 },
          folders: 3,
          bytes: 1_500_000,
        }),
      ),
    ).toBe("1,200 images, 2 zips, 3 folders · 1.5 MB");
  });
});

describe("loadFolderPreview", () => {
  const sample = (has_thumb: boolean) => ({ id: 1, has_thumb }) as MediaItem;

  it("reuses a recent preview whose samples all have thumbnails", async () => {
    mockedGetJson.mockResolvedValue(makePreview({ samples: [sample(true)] }));
    await loadFolderPreview(7, 1_000);
    await loadFolderPreview(7, 2_000);
    expect(mockedGetJson).toHaveBeenCalledTimes(1);
    await loadFolderPreview(7, 40_000);
    expect(mockedGetJson).toHaveBeenCalledTimes(2);
  });

  it("refetches while samples are still missing thumbnails", async () => {
    mockedGetJson.mockClear();
    mockedGetJson.mockResolvedValue(makePreview({ samples: [sample(false)] }));
    await loadFolderPreview(8, 1_000);
    await loadFolderPreview(8, 2_000);
    expect(mockedGetJson).toHaveBeenCalledTimes(2);
  });
});
