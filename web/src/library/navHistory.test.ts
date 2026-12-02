import { describe, expect, it } from "vitest";
import { isHistoryEntry, NavHistoryStack, sameNav } from "./navHistory";

describe("navHistory", () => {
  const all = { view: "all" as const, folderId: null, flat: true };
  const folder = { view: "folder" as const, folderId: 7, flat: false };
  const zipRoot = { view: "zip" as const, folderId: 7, flat: false, zipMediaId: 99, zipSubpath: "" };
  const zipSub = { view: "zip" as const, folderId: 7, flat: false, zipMediaId: 99, zipSubpath: "inside" };

  it("pushes, deduplicates, and tracks back/forward bounds", () => {
    const stack = new NavHistoryStack({ nav: all, focusOpen: false, focusKey: null, openProject: null });
    expect(stack.canGoBack()).toBe(false);
    expect(stack.canGoForward()).toBe(false);

    const dup = stack.push({ nav: all, focusOpen: false, focusKey: null, openProject: null });
    expect(dup.pushed).toBe(false);
    expect(stack.canGoBack()).toBe(false);

    const step1 = stack.push({ nav: folder, focusOpen: false, focusKey: null, openProject: null });
    expect(step1.pushed).toBe(true);
    expect(step1.entry.index).toBe(1);
    expect(stack.canGoBack()).toBe(true);
    expect(stack.canGoForward()).toBe(false);

    const step2 = stack.push({ nav: zipRoot, focusOpen: false, focusKey: null, openProject: null });
    expect(step2.entry.index).toBe(2);

    const step3 = stack.push({ nav: zipSub, focusOpen: false, focusKey: null, openProject: null });
    expect(step3.entry.index).toBe(3);

    stack.syncToPopped(step1.entry);
    expect(stack.canGoBack()).toBe(true);
    expect(stack.canGoForward()).toBe(true);
    expect(sameNav(stack.current().nav, folder)).toBe(true);
  });

  it("replaces focus key in-place without adding extra back steps", () => {
    const stack = new NavHistoryStack({ nav: folder, focusOpen: false, focusKey: null, openProject: null });
    stack.push({ nav: folder, focusOpen: true, focusKey: "m:1", openProject: null });
    const replaced = stack.replace({ nav: folder, focusOpen: true, focusKey: "m:2", openProject: null });
    expect(replaced.index).toBe(1);
    expect(stack.previous()?.focusOpen).toBe(false);
    expect(isHistoryEntry(replaced)).toBe(true);
    expect(isHistoryEntry({ foo: "bar" })).toBe(false);
  });
});
