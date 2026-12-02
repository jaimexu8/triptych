import { describe, expect, it } from "vitest";
import { listZipSubpath, type ZipEntry } from "./zipTree";

function makeEntry(path: string, overrides: Partial<ZipEntry> = {}): ZipEntry {
  const clean = path.replace(/\/+$/, "");
  const name = clean.split("/").pop() ?? clean;
  const isDir = path.endsWith("/");
  return {
    path,
    name,
    type: isDir ? "folder" : "image",
    ext: isDir ? "" : name.split(".").pop() ?? "",
    size_bytes: isDir ? 0 : 1000,
    compressed_size: isDir ? 0 : 500,
    is_dir: isDir,
    encrypted: false,
    ...overrides,
  };
}

describe("listZipSubpath", () => {
  const entries: ZipEntry[] = [
    makeEntry("root_b.jpg"),
    makeEntry("root_a.jpg"),
    makeEntry("Trips/2024/beach.jpg", { size_bytes: 2500 }),
    makeEntry("Trips/2024/sunset.mp4", { type: "video", size_bytes: 5000 }),
    makeEntry("Trips/notes.txt", { type: "other", size_bytes: 100 }),
    makeEntry("EmptyDir/"),
  ];

  it("synthesizes virtual folders and sorts folders and files naturally at root", () => {
    const root = listZipSubpath(entries, "");
    expect(root.folders.map((f) => f.name)).toEqual(["EmptyDir", "Trips"]);
    expect(root.folders.find((f) => f.name === "Trips")).toEqual({
      name: "Trips",
      subpath: "Trips",
      fileCount: 3,
      totalBytes: 7600,
    });
    expect(root.files.map((f) => f.name)).toEqual(["root_a.jpg", "root_b.jpg"]);
    expect(root.breadcrumbs).toEqual([]);
  });

  it("navigates nested subfolders and builds breadcrumbs", () => {
    const trips = listZipSubpath(entries, "Trips");
    expect(trips.folders.map((f) => f.name)).toEqual(["2024"]);
    expect(trips.files.map((f) => f.name)).toEqual(["notes.txt"]);
    expect(trips.breadcrumbs).toEqual([{ label: "Trips", subpath: "Trips" }]);

    const y2024 = listZipSubpath(entries, "Trips/2024");
    expect(y2024.folders).toEqual([]);
    expect(y2024.files.map((f) => f.name)).toEqual(["beach.jpg", "sunset.mp4"]);
    expect(y2024.breadcrumbs).toEqual([
      { label: "Trips", subpath: "Trips" },
      { label: "2024", subpath: "Trips/2024" },
    ]);
  });
});
