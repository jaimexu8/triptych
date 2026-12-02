import { describe, expect, it } from "vitest";
import { bindingOf, bindingsFor, displayBinding, resolveKeymap } from "./keymap";

const key = (k: string, mods: Partial<{ ctrl: boolean; meta: boolean; alt: boolean; shift: boolean }> = {}) => ({
  key: k,
  ctrlKey: mods.ctrl ?? false,
  metaKey: mods.meta ?? false,
  altKey: mods.alt ?? false,
  shiftKey: mods.shift ?? false,
});

describe("bindingOf", () => {
  it("treats Ctrl and Cmd as Mod and upper-cases letters", () => {
    expect(bindingOf(key("z", { ctrl: true }))).toBe("Mod+Z");
    expect(bindingOf(key("z", { meta: true }))).toBe("Mod+Z");
    expect(bindingOf(key("Z", { meta: true, shift: true }))).toBe("Mod+Shift+Z");
    expect(bindingOf(key("N", { shift: true }))).toBe("Shift+N");
  });

  it("drops Shift for symbols the shift key produced", () => {
    expect(bindingOf(key("?", { shift: true }))).toBe("?");
    expect(bindingOf(key("/"))).toBe("/");
    expect(bindingOf(key("+", { meta: true, shift: true }))).toBe("Mod+Plus");
    expect(bindingOf(key("-", { ctrl: true }))).toBe("Mod+-");
  });

  it("names space and ignores lone modifiers", () => {
    expect(bindingOf(key(" "))).toBe("Space");
    expect(bindingOf(key("Shift", { shift: true }))).toBeNull();
    expect(bindingOf(key("ArrowLeft", { alt: true }))).toBe("Alt+ArrowLeft");
  });
});

describe("resolveKeymap", () => {
  it("maps every default binding", () => {
    const map = resolveKeymap({});
    expect(map.get("Mod+Z")).toBe("undo");
    expect(map.get("Mod+Shift+Z")).toBe("redo");
    expect(map.get("3")).toBe("tag3");
    expect(map.get("?")).toBe("cheatSheet");
  });

  it("lets an override take a key from another action", () => {
    const overrides = { trash: "X" , move: "R" };
    const map = resolveKeymap(overrides);
    expect(map.get("X")).toBe("trash");
    expect(map.get("Delete")).toBeUndefined();
    expect(map.get("R")).toBe("move");
    expect(bindingsFor("rename", overrides)).toEqual(["F2"]);
  });

  it("an empty override unbinds the action", () => {
    expect(resolveKeymap({ autoAdvance: "" }).get("A")).toBeUndefined();
  });
});

describe("displayBinding", () => {
  it("uses platform symbols", () => {
    expect(displayBinding("Mod+Shift+Z", true)).toBe("⌘⇧Z");
    expect(displayBinding("Mod+Shift+Z", false)).toBe("Ctrl+Shift+Z");
  });
});
