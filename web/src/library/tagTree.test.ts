import { describe, expect, it } from "vitest";
import {
  activeTagToken,
  canReparentTag,
  insertTagSuggestion,
  matchTagQuery,
  quoteTagValue,
  tagClause,
  tagDescendants,
  tagDisplayPath,
} from "./tagTree";
import type { Tag } from "./types";

function tag(partial: Partial<Tag> & Pick<Tag, "id" | "name" | "path">): Tag {
  return {
    parent_id: null,
    color: null,
    custom_color: null,
    pinned_slot: null,
    implies_important: false,
    media_count: 0,
    ...partial,
  };
}

describe("tagTree helpers", () => {
  it("quotes values that need it", () => {
    expect(quoteTagValue("beach")).toBe("beach");
    expect(quoteTagValue("New York")).toBe('"New York"');
  });

  it("builds inclusive exact and negated clauses", () => {
    expect(tagClause("beach")).toBe("tag:beach");
    expect(tagClause("beach", { exact: true })).toBe("tag:=beach");
    expect(tagClause("New York", { negate: true })).toBe('-tag:"New York"');
  });

  it("matches by name or path", () => {
    const tags = [
      tag({ id: 1, name: "beach", path: "Trips/beach", parent_id: 2 }),
      tag({ id: 2, name: "Trips", path: "Trips" }),
      tag({ id: 3, name: "Alice", path: "People/Alice", parent_id: 4 }),
    ];
    expect(matchTagQuery(tags, "bea").map((t) => t.id)).toEqual([1]);
    expect(matchTagQuery(tags, "Trips").map((t) => t.id).sort()).toEqual([1, 2]);
  });

  it("finds and replaces the active tag token", () => {
    const token = activeTagToken("is:portrait tag:bea");
    expect(token).toEqual({ start: 12, prefix: "tag:", needle: "bea" });
    expect(token).not.toBeNull();
    if (token) {
      expect(insertTagSuggestion("is:portrait tag:bea", "beach", token)).toBe("is:portrait tag:beach");
    }
    expect(activeTagToken("tag:=New")?.prefix).toBe("tag:=");
  });

  it("computes descendants and display paths", () => {
    const tags = [
      tag({ id: 1, name: "People", path: "People" }),
      tag({ id: 2, name: "Family", path: "People/Family", parent_id: 1 }),
      tag({ id: 3, name: "Alice", path: "People/Family/Alice", parent_id: 2 }),
    ];
    expect([...tagDescendants(tags, 1)].sort()).toEqual([1, 2, 3]);
    const alice = tags[2];
    expect(alice && tagDisplayPath(alice)).toBe("People › Family › Alice");
  });

  it("validates drag-and-drop tag reparenting targets", () => {
    const tags = [
      tag({ id: 1, name: "People", path: "People" }),
      tag({ id: 2, name: "Family", path: "People/Family", parent_id: 1 }),
      tag({ id: 3, name: "Alice", path: "People/Family/Alice", parent_id: 2 }),
      tag({ id: 4, name: "Trips", path: "Trips" }),
    ];
    expect(canReparentTag(tags, 4, 1)).toBe(true);
    expect(canReparentTag(tags, 3, 4)).toBe(true);
    expect(canReparentTag(tags, 3, null)).toBe(true);
    expect(canReparentTag(tags, 1, 1)).toBe(false);
    expect(canReparentTag(tags, 1, 2)).toBe(false);
    expect(canReparentTag(tags, 1, 3)).toBe(false);
    expect(canReparentTag(tags, 2, 1)).toBe(false);
    expect(canReparentTag(tags, 1, null)).toBe(false);
    expect(canReparentTag(tags, 99, 1)).toBe(false);
    expect(canReparentTag(tags, 4, 99)).toBe(false);
  });
});
