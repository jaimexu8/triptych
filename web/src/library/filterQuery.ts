function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function clauseRegex(clause: string, flags = ""): RegExp | null {
  const trimmed = clause.trim();
  if (!trimmed) return null;
  return new RegExp(`(?<=^|\\s)${escapeRegExp(trimmed)}(?=\\s|$)`, flags);
}

export function hasClause(query: string, clause: string): boolean {
  const re = clauseRegex(clause);
  return re ? re.test(query) : false;
}

export function appendClause(query: string, clause: string): string {
  const current = query.trim();
  const addition = clause.trim();
  if (!addition) return current;
  return current ? `${current} ${addition}` : addition;
}

export function removeClause(query: string, clause: string): string {
  const re = clauseRegex(clause, "g");
  if (!re) return query.trim();
  return query.replace(re, "").replace(/\s+/g, " ").trim();
}

export function toggleClause(query: string, clause: string): string {
  if (!clause.trim()) return query.trim();
  return hasClause(query, clause) ? removeClause(query, clause) : appendClause(query, clause);
}
