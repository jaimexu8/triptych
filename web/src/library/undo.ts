export interface UndoResult {
  batch_id: string | null;
  description: string | null;
  skipped: { name: string; reason: string }[];
}

export function undoMessage(verb: string, nothing: string, res: UndoResult): string {
  if (res.batch_id === null || res.description === null) return nothing;
  const first = res.skipped[0];
  if (first === undefined) return `${verb}: ${res.description}`;
  const others = res.skipped.length - 1;
  const more = others > 0 ? ` and ${String(others)} more` : "";
  return `${verb}: ${res.description}. Skipped ${first.name}${more}: ${first.reason}`;
}
