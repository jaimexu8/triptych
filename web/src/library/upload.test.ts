import { describe, expect, it } from "vitest";
import { type SendFile, uploadFiles } from "./upload";

function file(name: string): File {
  return new File(["x"], name, { lastModified: 1 });
}

describe("uploadFiles", () => {
  it("sends every file into one undo batch and reports failures by name", async () => {
    const calls: [number, string, string | null][] = [];
    const send: SendFile = (folderId, f, batchId) => {
      calls.push([folderId, f.name, batchId]);
      if (f.name === "notes.txt") return Promise.reject(new Error("notes.txt is not an image, video, or zip file"));
      return Promise.resolve({ media_id: calls.length, name: f.name === "a.png" ? "a copy.png" : f.name, batch_id: "b1" });
    };

    const summary = await uploadFiles(7, [file("a.png"), file("notes.txt"), file("c.mp4")], send);

    expect(calls).toEqual([
      [7, "a.png", null],
      [7, "notes.txt", "b1"],
      [7, "c.mp4", "b1"],
    ]);
    expect(summary).toEqual({
      uploaded: ["a copy.png", "c.mp4"],
      failed: [{ name: "notes.txt", reason: "notes.txt is not an image, video, or zip file" }],
      batchId: "b1",
    });
  });
});
