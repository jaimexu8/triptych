interface ParsedClause {
  raw: string;
  base: string;
  negated: boolean;
}

const TOKEN_RE = /(?:[^\s"]|"(?:[^"\\]|\\.)*"|")+/g;

function parseClauses(query: string): ParsedClause[] {
  const tokens = query.match(TOKEN_RE) ?? [];
  const clauses: ParsedClause[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i];
    if (token === undefined) continue;
    const next = tokens[i + 1];
    if (next !== undefined && (/^not$/i.test(token) || token === "-" || token === "!")) {
      clauses.push({ raw: `${token} ${next}`, base: next, negated: true });
      i++;
    } else if ((token.startsWith("-") || token.startsWith("!")) && token.length > 1) {
      clauses.push({ raw: token, base: token.slice(1), negated: true });
    } else {
      clauses.push({ raw: token, base: token, negated: false });
    }
  }
  return clauses;
}

function parseTarget(clause: string): ParsedClause | null {
  const parsed = parseClauses(clause);
  return parsed.length === 1 ? (parsed[0] ?? null) : null;
}

function sameBase(a: ParsedClause, b: ParsedClause): boolean {
  return a.base.toLowerCase() === b.base.toLowerCase();
}

export function hasClause(query: string, clause: string): boolean {
  const target = parseTarget(clause);
  if (!target) return false;
  return parseClauses(query).some((c) => c.negated === target.negated && sameBase(c, target));
}

export function appendClause(query: string, clause: string): string {
  const current = query.trim();
  const addition = clause.trim();
  if (!addition) return current;
  return current ? `${current} ${addition}` : addition;
}

export function removeClause(query: string, clause: string): string {
  const target = parseTarget(clause);
  if (!target) return query.trim();
  return parseClauses(query)
    .filter((c) => !(c.negated === target.negated && sameBase(c, target)))
    .map((c) => c.raw)
    .join(" ");
}

export function toggleClause(query: string, clause: string): string {
  const target = parseTarget(clause);
  if (!target) return query.trim();
  const clauses = parseClauses(query);
  if (clauses.some((c) => c.negated === target.negated && sameBase(c, target))) {
    return clauses
      .filter((c) => !(c.negated === target.negated && sameBase(c, target)))
      .map((c) => c.raw)
      .join(" ");
  }
  let replaced = false;
  const next: string[] = [];
  for (const c of clauses) {
    if (c.negated !== target.negated && sameBase(c, target)) {
      if (!replaced) {
        next.push(target.raw);
        replaced = true;
      }
    } else {
      next.push(c.raw);
    }
  }
  if (!replaced) next.push(target.raw);
  return next.join(" ");
}
