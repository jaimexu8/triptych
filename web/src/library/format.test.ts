import { describe, expect, it } from "vitest";
import { formatBytes, formatCount, formatDate, formatDuration } from "./format";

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

  it("handles formatDate edge cases including null, epoch 0, and pre-1970 timestamps", () => {
    expect(formatDate(null)).toBe("");

    const epoch = formatDate(0);
    expect(epoch.length).toBeGreaterThan(0);
    expect(epoch).toMatch(/1969|1970/);

    const recent = formatDate(Date.UTC(2024, 5, 15, 12, 30));
    expect(recent).toContain("2024");

    const preEpoch = formatDate(Date.UTC(1969, 6, 20, 20, 17));
    expect(preEpoch).toContain("1969");
  });

  it("formats counts with US thousand separators", () => {
    expect(formatCount(0)).toBe("0");
    expect(formatCount(1_234_567)).toBe("1,234,567");
  });
});
