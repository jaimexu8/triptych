import { describe, expect, it } from "vitest";
import { formatBytes, formatDuration } from "./format";

describe("format", () => {
  it("formats sizes in decimal units", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(48_000_000)).toBe("48.0 MB");
    expect(formatBytes(1_500_000_000)).toBe("1.5 GB");
    expect(formatBytes(250_000)).toBe("250 KB");
  });

  it("formats durations as m:ss or h:mm:ss", () => {
    expect(formatDuration(null)).toBe("");
    expect(formatDuration(5_000)).toBe("0:05");
    expect(formatDuration(200_000)).toBe("3:20");
    expect(formatDuration(3_725_000)).toBe("1:02:05");
  });
});
