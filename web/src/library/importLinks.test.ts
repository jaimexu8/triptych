import { describe, expect, it } from "vitest";
import { importMessages } from "./importLinks";
import type { BatchJob, ImportResult } from "./types";

function job(status: BatchJob["status"], result: Partial<ImportResult> | null, error: string | null = null): BatchJob {
  return {
    id: "job-1",
    kind: "import",
    label: "Importing from link",
    status,
    done: 0,
    total: 0,
    batch_id: "b",
    error,
    result: result && { folders: [], imported: 0, skipped: 0, failed: [], ...result },
    origin: null,
    created_at: 0,
    updated_at: 0,
  };
}

describe("importMessages", () => {
  it("names the folder and can be undone", () => {
    expect(importMessages(job("completed", { folders: ["Trip [a1]"], imported: 12 }))).toEqual({
      messages: ["Imported 12 files into Trip [a1]"],
      undoable: true,
    });
  });

  it("reports skipped and failed files without offering undo when nothing was saved", () => {
    expect(importMessages(job("completed", { skipped: 1, failed: ["Link 1, file 1: cut off", "Link 1, file 2: cut off"] }))).toEqual({
      messages: ["Skipped 1 file already in your library", "Import problem: Link 1, file 1: cut off (and 1 more)"],
      undoable: false,
    });
  });

  it("keeps the undo for files saved before a cancel or failure", () => {
    const partial = { folders: ["A [1]", "B [2]"], imported: 5 };
    expect(importMessages(job("cancelled", partial))).toEqual({
      messages: ["Imported 5 files into 2 folders", "Importing from link cancelled"],
      undoable: true,
    });
    expect(importMessages(job("failed", null, "disk full")).messages).toEqual(["Importing from link failed: disk full"]);
  });
});
