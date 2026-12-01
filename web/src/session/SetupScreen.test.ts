import { describe, expect, it } from "vitest";
import { strength } from "./SetupScreen";

describe("strength", () => {
  it("returns 0 for an empty passphrase", () => {
    expect(strength("")).toBe(0);
  });

  it("scores higher as length and character classes increase", () => {
    const shortLower = strength("abc");
    const mediumLower = strength("abcdefgh");
    const mixed = strength("Abcd1234!");
    expect(shortLower).toBe(0);
    expect(mediumLower).toBeGreaterThan(shortLower);
    expect(mixed).toBeGreaterThanOrEqual(mediumLower);
  });

  it("rewards multi-word passphrases and caps at 4", () => {
    expect(strength("correct horse battery staple")).toBe(4);
    expect(strength("A1!b2@C3#d4$E5%f6^G7&h8*")).toBe(4);
    const twoWords = strength("alpha beta");
    const threeWords = strength("al pha beta");
    expect(threeWords).toBeGreaterThanOrEqual(twoWords);
  });
});
