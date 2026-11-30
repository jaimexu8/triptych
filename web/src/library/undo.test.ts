import { describe, expect, it } from "vitest";
import { undoMessage } from "./undo";

describe("undoMessage", () => {
  it("says when there is nothing to undo", () => {
    expect(undoMessage("Undone", "Nothing to undo", { batch_id: null, description: null, skipped: [] })).toBe(
      "Nothing to undo",
    );
  });

  it("describes the step", () => {
    expect(undoMessage("Undone", "Nothing to undo", { batch_id: "b", description: "Move 2 items", skipped: [] })).toBe(
      "Undone: Move 2 items",
    );
  });

  it("names skipped files and why", () => {
    const skipped = [
      { name: "cafe.gif", reason: "it was changed elsewhere" },
      { name: "eiffel.png", reason: "it was changed elsewhere" },
    ];
    expect(undoMessage("Redone", "Nothing to redo", { batch_id: "b", description: "Move 3 items", skipped })).toBe(
      "Redone: Move 3 items. Skipped cafe.gif and 1 more: it was changed elsewhere",
    );
  });
});
