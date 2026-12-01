import { describe, expect, it } from "vitest";
import { resolveNextImportant } from "./Home";

describe("resolveNextImportant", () => {
  const noLookup = () => undefined;

  it("uses explicit nextImportant when provided", () => {
    const targets = { media_ids: [5], folder_ids: [] };
    expect(resolveNextImportant(targets, true, false, { important: false }, noLookup)).toBe(false);
    expect(resolveNextImportant(targets, true, true, { important: true }, noLookup)).toBe(true);
  });

  it("toggles from focusItem for selection-based bulk actions", () => {
    const targets = { media_ids: [1, 2], folder_ids: [] };
    expect(resolveNextImportant(targets, false, undefined, { important: false }, noLookup)).toBe(true);
    expect(resolveNextImportant(targets, false, undefined, { important: true }, noLookup)).toBe(false);
    expect(resolveNextImportant(targets, false, undefined, undefined, noLookup)).toBe(true);
  });

  it("derives current state from target lookup when explicit targets omit nextImportant", () => {
    const items: Record<string, { important: boolean }> = {
      "m:5": { important: true },
      "f:9": { important: true },
      "m:6": { important: false },
    };
    const lookup = (key: string) => items[key];

    expect(resolveNextImportant({ media_ids: [5], folder_ids: [] }, true, undefined, { important: false }, lookup)).toBe(
      false,
    );
    expect(resolveNextImportant({ media_ids: [6], folder_ids: [] }, true, undefined, { important: true }, lookup)).toBe(
      true,
    );
    expect(resolveNextImportant({ media_ids: [], folder_ids: [9] }, true, undefined, undefined, lookup)).toBe(false);
    expect(resolveNextImportant({ media_ids: [99], folder_ids: [] }, true, undefined, undefined, lookup)).toBe(true);
  });
});
