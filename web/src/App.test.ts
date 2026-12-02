import { describe, expect, it } from "vitest";
import { nextStateOnLock, nextStateOnPollError, nextStateOnSession } from "./App";

describe("App session state transitions", () => {
  it("never falls back to locked after quitting", () => {
    expect(nextStateOnLock("stopped")).toBe("stopped");
    expect(nextStateOnSession("stopped", "locked")).toBe("stopped");
    expect(nextStateOnSession("stopped", "unlocked")).toBe("stopped");
    expect(nextStateOnPollError("stopped")).toBe("stopped");
  });

  it("still transitions normally when not quitting", () => {
    expect(nextStateOnLock("unlocked")).toBe("locked");
    expect(nextStateOnSession("loading", "unlocked")).toBe("unlocked");
    expect(nextStateOnPollError("unlocked")).toBe("locked");
    expect(nextStateOnPollError("locked")).toBe("unreachable");
  });
});
