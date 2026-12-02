import { describe, expect, it } from "vitest";
import { MIN_AUTO_UNLOCK_LENGTH, shouldAutoUnlock } from "./UnlockScreen";

describe("shouldAutoUnlock", () => {
  it("waits until at least the minimum passphrase length", () => {
    expect(shouldAutoUnlock("short", "", false, false, 0)).toBe(false);
    expect(shouldAutoUnlock("1234567", "", false, false, 0)).toBe(false);
    expect(shouldAutoUnlock("1".repeat(MIN_AUTO_UNLOCK_LENGTH), "", false, false, 0)).toBe(true);
  });

  it("does not re-attempt the same candidate or run while busy/throttled", () => {
    expect(shouldAutoUnlock("my-passphrase", "my-passphrase", false, false, 0)).toBe(false);
    expect(shouldAutoUnlock("my-passphrase!", "my-passphrase", false, false, 0)).toBe(true);
    expect(shouldAutoUnlock("my-passphrase", "", true, false, 0)).toBe(false);
    expect(shouldAutoUnlock("my-passphrase", "", false, true, 0)).toBe(false);
    expect(shouldAutoUnlock("my-passphrase", "", false, false, Date.now() + 2000)).toBe(false);
  });
});
