import { describe, expect, it } from "vitest";
import { appendClause, hasClause, removeClause, toggleClause } from "./filterQuery";

describe("filterQuery", () => {
  it("appends clauses with clean spacing", () => {
    expect(appendClause("", "is:portrait")).toBe("is:portrait");
    expect(appendClause("   ", "is:portrait")).toBe("is:portrait");
    expect(appendClause("is:important", "is:landscape")).toBe("is:important is:landscape");
    expect(appendClause("  is:important  ", "  type:image  ")).toBe("is:important type:image");
    expect(appendClause("is:important", "   ")).toBe("is:important");
  });

  it("checks standalone clauses without substring false positives", () => {
    expect(hasClause("is:important type:image", "is:important")).toBe(true);
    expect(hasClause("-is:important", "is:important")).toBe(false);
    expect(hasClause("!is:important", "is:important")).toBe(false);
    expect(hasClause("NOT is:important", "is:important")).toBe(false);
    expect(hasClause("is:important_extra", "is:important")).toBe(false);
    expect(hasClause('tag:"New York" is:portrait', 'tag:"New York"')).toBe(true);
    expect(hasClause('-tag:"New York" is:portrait', 'tag:"New York"')).toBe(false);
    expect(hasClause('-tag:"New York" is:portrait', '-tag:"New York"')).toBe(true);
    expect(hasClause("is:important", "")).toBe(false);
  });

  it("matches clauses case-insensitively like the backend parser", () => {
    expect(hasClause("IS:PORTRAIT", "is:portrait")).toBe(true);
    expect(hasClause("Is:Portrait TYPE:IMAGE", "type:image")).toBe(true);
    expect(hasClause('TAG:"New York"', 'tag:"New York"')).toBe(true);
    expect(hasClause("-IS:PORTRAIT", "is:portrait")).toBe(false);
    expect(hasClause("-IS:PORTRAIT", "-is:portrait")).toBe(true);
    expect(toggleClause("IS:PORTRAIT", "is:portrait")).toBe("");
    expect(toggleClause("TYPE:IMAGE IS:PORTRAIT", "is:portrait")).toBe("TYPE:IMAGE");
    expect(removeClause("is:portrait IS:PORTRAIT", "is:portrait")).toBe("");
  });

  it("removes quoted and negated clauses cleanly", () => {
    expect(removeClause('-tag:"New York" is:portrait', '-tag:"New York"')).toBe("is:portrait");
    expect(removeClause('is:important -tag:"New York" type:image', '-tag:"New York"')).toBe("is:important type:image");
    expect(removeClause('tag:"New York"', 'tag:"New York"')).toBe("");
    expect(removeClause("is:portrait is:portrait", "is:portrait")).toBe("");
  });

  it("handles regex metacharacters in clauses safely", () => {
    expect(removeClause('tag:"C++ (v2)" is:important', 'tag:"C++ (v2)"')).toBe("is:important");
    expect(removeClause("name:photo.jpg name:photoXjpg", "name:photo.jpg")).toBe("name:photoXjpg");
    expect(removeClause("size>10MB tag:a+b [test]", "tag:a+b")).toBe("size>10MB [test]");
    expect(hasClause("tag:a.b", "tag:a.b")).toBe(true);
    expect(hasClause("tag:axb", "tag:a.b")).toBe(false);
  });

  it("toggles clauses on and off and replaces negated counterparts", () => {
    expect(toggleClause("", "is:portrait")).toBe("is:portrait");
    expect(toggleClause("is:portrait", "is:portrait")).toBe("");
    expect(toggleClause("is:important type:video", "is:landscape")).toBe("is:important type:video is:landscape");
    expect(toggleClause("is:important is:landscape type:video", "is:landscape")).toBe("is:important type:video");
    expect(toggleClause("-is:portrait", "is:portrait")).toBe("is:portrait");
    expect(toggleClause("type:image -IS:PORTRAIT", "is:portrait")).toBe("type:image is:portrait");
    expect(toggleClause("!is:portrait type:image", "is:portrait")).toBe("is:portrait type:image");
    expect(toggleClause("NOT is:portrait type:image", "is:portrait")).toBe("is:portrait type:image");
    expect(toggleClause("type:image -is:portrait -IS:PORTRAIT", "is:portrait")).toBe("type:image is:portrait");
    expect(toggleClause('tag:"New York" is:portrait', '-tag:"New York"')).toBe('-tag:"New York" is:portrait');
    expect(toggleClause('-tag:"New York" is:portrait', '-tag:"New York"')).toBe("is:portrait");
    expect(toggleClause("is:portrait", '-tag:"New York"')).toBe('is:portrait -tag:"New York"');
  });
});
