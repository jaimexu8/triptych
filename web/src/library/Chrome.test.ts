import { describe, expect, it } from "vitest";
import {
  currentJob,
  driveProblemText,
  isLibraryView,
  jobProgressText,
  type Place,
  unsavedText,
  uploadProgressText,
} from "./Chrome";
import type { BatchJob } from "./types";

describe("isLibraryView", () => {
  it("returns true for library browsing views", () => {
    const libraryViews: Place[] = [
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
    expect(jobProgressText(job({ paused: true }))).toBe(
      "Extracting Trip.zip: 312 / 1,040, paused because the site asked to slow down",
    );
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

describe("uploadProgressText", () => {
  const upload = { name: "trip.zip", sent: 1_500_000_000, size: 6_000_000_000, position: 1, count: 1 };

  it("shows how much was sent, and which file when there are several", () => {
    expect(uploadProgressText(upload)).toBe("Uploading trip.zip: 1.5 GB / 6.0 GB");
    expect(uploadProgressText({ ...upload, position: 2, count: 3 })).toBe("Uploading trip.zip (2 of 3): 1.5 GB / 6.0 GB");
  });

  it("shortens long names but keeps the extension", () => {
    const text = uploadProgressText({ ...upload, name: `${"holiday-".repeat(20)}2024.zip` });
    expect(text).toBe("Uploading holiday-holiday-ho…day-2024.zip: 1.5 GB / 6.0 GB");
  });

  it("says it is saving once everything was sent", () => {
    expect(uploadProgressText({ ...upload, sent: upload.size })).toBe("Saving trip.zip");
  });
});

describe("driveProblemText", () => {
  it("says what is stopping Drive changes", () => {
    expect(driveProblemText({ blocked_by: null, last_error: null, waiting: 3 })).toBeNull();
    expect(driveProblemText({ blocked_by: null, last_error: "DriveOfflineError", waiting: 0 })).toBe(
      "Google Drive offline",
    );
    expect(driveProblemText({ blocked_by: "full", last_error: null, waiting: 2 })).toBe(
      "Google Drive is full, 2 waiting",
    );
    expect(driveProblemText({ blocked_by: "sign_in", last_error: "OAuthError", waiting: 1 })).toBe(
      "Sign in to Google Drive again in Settings, 1 waiting",
    );
  });
});

describe("unsavedText", () => {
  it("names a single file and counts several", () => {
    expect(unsavedText(["trip.zip"])).toBe("trip.zip isn't on Google Drive");
    expect(unsavedText(["a.zip", "b.zip"])).toBe("2 files aren't on Google Drive");
  });
});
