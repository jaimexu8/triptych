import { describe, expect, it } from "vitest";
import { type ExportEntry, exportStatusText } from "./ExportsList";

function entry(over: Partial<ExportEntry>): ExportEntry {
  return {
    id: 1,
    project_id: 1,
    project_name: "Trip",
    format: "pdf",
    status: "completed",
    progress: 1,
    error: null,
    created_at: 0,
    file_name: "Trip.pdf",
    destination: "drive",
    folder_id: 3,
    media_id: 4,
    ...over,
  };
}

describe("exportStatusText", () => {
  it("says where a finished export went", () => {
    expect(exportStatusText(entry({}))).toBe("Saved to Google Drive");
    expect(exportStatusText(entry({ destination: "local" }))).toBe("Saved on this computer");
  });

  it("shows progress and failures", () => {
    expect(exportStatusText(entry({ status: "running", progress: 0.42 }))).toBe("Exporting, 42%");
    expect(exportStatusText(entry({ status: "running", stage: "uploading", progress: 0.9 }))).toBe("Uploading to Drive, 90%");
    expect(exportStatusText(entry({ status: "failed", error: "disk full" }))).toBe("Failed: disk full");
  });
});
