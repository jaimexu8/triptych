import { describe, expect, it } from "vitest";
import { isLibraryView, type Place } from "./Chrome";

describe("isLibraryView", () => {
  it("returns true for library browsing views", () => {
    const libraryViews: Place[] = ["sources", "folder", "all", "recent", "important"];
    for (const view of libraryViews) {
      expect(isLibraryView(view)).toBe(true);
    }
  });

  it("returns false for non-library views", () => {
    const nonLibraryViews: Place[] = ["settings", "duplicates", "projects", "project_editor"];
    for (const view of nonLibraryViews) {
      expect(isLibraryView(view)).toBe(false);
    }
  });
});
