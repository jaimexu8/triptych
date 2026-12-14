import type { Tag } from "./types";

export const TAG_DRAG_TYPE = "application/x-triptych-tag";

export function tagChildren(tags: readonly Tag[], parentId: number | null): Tag[] {
  return tags.filter((t) => t.parent_id === parentId);
}

export function tagDescendants(tags: readonly Tag[], id: number): Set<number> {
  const found = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of tags) {
      if (t.parent_id !== null && found.has(t.parent_id) && !found.has(t.id)) {
        found.add(t.id);
        grew = true;
      }
    }
  }
  return found;
}

export function canReparentTag(tags: readonly Tag[], draggedId: number, newParentId: number | null): boolean {
  const dragged = tags.find((t) => t.id === draggedId);
  if (!dragged) return false;
  if (dragged.parent_id === newParentId) return false;
  if (newParentId === null) return true;
  if (!tags.some((t) => t.id === newParentId)) return false;
  return !tagDescendants(tags, draggedId).has(newParentId);
}

export function tagDisplayPath(tag: Pick<Tag, "name" | "path">): string {
  return tag.path.includes("/") ? tag.path.replaceAll("/", " › ") : tag.name;
}

export function quoteTagValue(value: string): string {
  if (/^[A-Za-z0-9_.+-]+$/.test(value)) return value;
  return `"${value.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
}

export function tagClause(name: string, opts?: { exact?: boolean; negate?: boolean }): string {
  const body = opts?.exact ? `tag:=${quoteTagValue(name)}` : `tag:${quoteTagValue(name)}`;
  return opts?.negate ? `-${body}` : body;
}

export function matchTagQuery(tags: Tag[], needle: string): Tag[] {
  const q = needle.trim().toLowerCase();
  if (!q) return tags;
  return tags.filter((t) => t.name.toLowerCase().includes(q) || t.path.toLowerCase().includes(q));
}

/** Incomplete `tag:` / `tag:=` / `-tag:` token at the end of a query, if any. */
export function activeTagToken(query: string): { start: number; prefix: string; needle: string } | null {
  const match = /(?:^|\s)(-?tag:=?)([^\s]*)$/i.exec(query);
  if (!match) return null;
  const full = match[0];
  const prefix = match[1] ?? "tag:";
  const needle = (match[2] ?? "").replace(/^"|"$/g, "");
  const leading = full.startsWith(" ") || full.startsWith("\t") ? 1 : 0;
  return { start: match.index + leading, prefix, needle };
}

export function insertTagSuggestion(query: string, tagName: string, token: { start: number; prefix: string }): string {
  const before = query.slice(0, token.start);
  const clause = `${token.prefix}${quoteTagValue(tagName)}`;
  return `${before}${clause}`;
}
