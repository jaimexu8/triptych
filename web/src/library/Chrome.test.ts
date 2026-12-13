import { describe, expect, it } from "vitest";
import { currentJob, isLibraryView, jobProgressText, type Place } from "./Chrome";
import type { BatchJob } from "./types";

describe("isLibraryView", () => {
  it("returns true for library browsing views", () => {
    const libraryViews: Place[] = [
      "sources",
      "folder",
      "all",
      "recent",
      "important",
      "archive",
    ];
    for (const view of libraryViews) {
      expect(isLibraryView(view)).toBe(true);
    }
  });

  it("returns false for non-library views", () => {
    const nonLibraryViews: Place[] = [
      "settings",
      "duplicates",
      "trash",
      "projects",
      "project_editor",
      "zip",
    ];
    for (const view of nonLibraryViews) {
      expect(isLibraryView(view)).toBe(false);
    }
  });
});

function job(overrides: Partial<BatchJob>): BatchJob {
  return {
    id: "job-1",
    kind: "extract",
    label: "Extracting Trip.zip",
    status: "running",
    done: 312,
    total: 1040,
    batch_id: "b",
    error: null,
    result: null,
    origin: null,
    created_at: 0,
    updated_at: 0,
    ...overrides,
  };
}

describe("jobProgressText", () => {
  it("names the device that started the job", () => {
    expect(jobProgressText(job({ origin: "Mac" }))).toBe(
      "Extracting Trip.zip, started on Mac: 312 / 1,040",
    );
  });

  it("leaves out the device for jobs the server started itself", () => {
    expect(jobProgressText(job({}))).toBe("Extracting Trip.zip: 312 / 1,040");
  });

  it("shows exports as a percentage", () => {
    expect(
      jobProgressText(
        job({
          kind: "export",
          label: "Exporting Trip",
          done: 40,
          total: 100,
          origin: "Windows",
        }),
      ),
    ).toBe("Exporting Trip, started on Windows: 40%");
  });
});

describe("currentJob", () => {
  it("shows one job: the running one, with how many more are queued", () => {
    const queued = job({ id: "a", status: "queued" });
    const running = job({ id: "b", status: "running" });
    expect(currentJob([queued, running, job({ id: "c", status: "queued" })])).toEqual({ job: running, more: 2 });
    expect(currentJob([queued])).toEqual({ job: queued, more: 0 });
    expect(currentJob([])).toBeNull();
  });
});
