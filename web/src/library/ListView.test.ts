import { describe, expect, it } from "vitest";
import { orderedColumns } from "./ListView";

describe("orderedColumns", () => {
  it("returns all default columns in order with default widths", () => {
    const cols = orderedColumns({});
    expect(cols.map((c) => c.id)).toEqual(["name", "type", "size", "dimensions", "duration", "modified", "tags"]);
    expect(cols.find((c) => c.id === "name")?.width).toBe(320);
    expect(cols.find((c) => c.id === "size")?.width).toBe(96);
  });

  it("applies custom order, appends omitted columns, and ignores unknown ids", () => {
    const cols = orderedColumns({ order: ["tags", "unknown", "name", "size"] });
    expect(cols.map((c) => c.id)).toEqual(["tags", "name", "size", "type", "dimensions", "duration", "modified"]);
  });

  it("hides requested columns but never hides name", () => {
    const cols = orderedColumns({ hidden: ["name", "duration", "tags"] });
    expect(cols.map((c) => c.id)).toEqual(["name", "type", "size", "dimensions", "modified"]);
  });

  it("overrides configured column widths without mutating defaults", () => {
    const resized = orderedColumns({ widths: { name: 480, size: 140 } });
    expect(resized.find((c) => c.id === "name")?.width).toBe(480);
    expect(resized.find((c) => c.id === "size")?.width).toBe(140);
    expect(resized.find((c) => c.id === "type")?.width).toBe(100);

    const defaults = orderedColumns({});
    expect(defaults.find((c) => c.id === "name")?.width).toBe(320);
  });
});
