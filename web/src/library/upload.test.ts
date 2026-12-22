import { describe, expect, it } from "vitest";
import { DuplicateUploadError, type SendFile, uploadFiles } from "./upload";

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

    const summary = await uploadFiles(7, [file("a.png"), file("notes.txt"), file("c.mp4")], { send });

    expect(calls).toEqual([
      [7, "a.png", null],
      [7, "notes.txt", "b1"],
      [7, "c.mp4", "b1"],
    ]);
    expect(summary).toEqual({
      uploaded: ["a copy.png", "c.mp4"],
      failed: [{ name: "notes.txt", reason: "notes.txt is not an image, video, or zip file" }],
      duplicates: [],
      batchId: "b1",
    });
  });

  it("holds back files already in the library and sends them only when allowed, in the same batch", async () => {
    const copy = { id: 3, name: "a.png", rel_path: "Paris/a.png" };
    const calls: [string, string | null, boolean][] = [];
    const send: SendFile = (_folderId, f, batchId, allowDuplicate) => {
      calls.push([f.name, batchId, allowDuplicate]);
      if (f.name === "a.png" && !allowDuplicate) return Promise.reject(new DuplicateUploadError("a.png is already in the library", [copy]));
      return Promise.resolve({ media_id: 9, name: f.name, batch_id: batchId ?? "b1" });
    };
    const dup = file("a.png");

    const first = await uploadFiles(7, [dup, file("b.png")], { send });
    expect(first.uploaded).toEqual(["b.png"]);
    expect(first.failed).toEqual([]);
    expect(first.duplicates).toEqual([{ file: dup, copies: [copy] }]);

    const second = await uploadFiles(7, [dup], { send, allowDuplicates: true, batchId: first.batchId });
    expect(second.uploaded).toEqual(["a.png"]);
    expect(calls).toEqual([
      ["a.png", null, false],
      ["b.png", null, false],
      ["a.png", "b1", true],
    ]);
  });
});
