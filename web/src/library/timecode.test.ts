import { describe, expect, it } from "vitest";
import { formatTimecode, parseTimecode } from "./timecode";

describe("parseTimecode", () => {
  it("accepts plain seconds and minutes:seconds", () => {
    expect(parseTimecode("90")).toBe(90);
    expect(parseTimecode("1:30")).toBe(90);
    expect(parseTimecode(" 2:05.5 ")).toBe(125.5);
    expect(parseTimecode("1:02:03")).toBe(3723);
    expect(parseTimecode("0:07")).toBe(7);
    expect(parseTimecode(".5")).toBe(0.5);
  });

  it("rejects malformed values", () => {
    for (const bad of ["", "abc", "1:", ":30", "1:75", "1:60:00", "1:2:3:4", "-5", "1.2.3"]) {
      expect(parseTimecode(bad)).toBeNull();
    }
  });
});

describe("formatTimecode", () => {
  it("writes minutes and seconds", () => {
    expect(formatTimecode(0)).toBe("0:00");
    expect(formatTimecode(7.25)).toBe("0:07.3");
    expect(formatTimecode(90)).toBe("1:30");
    expect(formatTimecode(125.5)).toBe("2:05.5");
    expect(formatTimecode(3723)).toBe("1:02:03");
    expect(formatTimecode(59.96)).toBe("1:00");
    expect(formatTimecode(12.345, 2)).toBe("0:12.35");
  });

  it("round-trips through the parser", () => {
    for (const value of [0, 4.5, 61.2, 600, 3599.9]) {
      expect(parseTimecode(formatTimecode(value))).toBeCloseTo(value, 5);
    }
  });
});
