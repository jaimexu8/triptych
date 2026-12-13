import { describe, expect, it } from "vitest";
import { loadExpanded, saveExpanded } from "./TagBrowser";

function memory(): Pick<Storage, "getItem" | "setItem"> {
  const store = new Map<string, string>();
  return {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => {
      store.set(key, value);
    },
  };
}

describe("tag browser expansions", () => {
  it("come back the same after closing and reopening", () => {
    const storage = memory();
    saveExpanded(new Set([3, 7]), storage);
    expect(loadExpanded(storage)).toEqual(new Set([3, 7]));
  });

  it("start collapsed when nothing was saved or the saved value is unreadable", () => {
    const storage = memory();
    expect(loadExpanded(storage)).toEqual(new Set());
    storage.setItem("triptych.tag-browser.expanded", "{not json");
    expect(loadExpanded(storage)).toEqual(new Set());
  });
});
