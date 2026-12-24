import type { BatchJob } from "./types";

function files(count: number): string {
  return `${String(count)} file${count === 1 ? "" : "s"}`;
}

export function importMessages(job: BatchJob): { messages: string[]; undoable: boolean } {
  const result = job.result && "imported" in job.result ? job.result : { folders: [], imported: 0, skipped: 0, failed: [] };
  const messages: string[] = [];
  if (result.imported > 0) {
    const [only] = result.folders;
    const where = only !== undefined && result.folders.length === 1 ? only : `${String(result.folders.length)} folders`;
    messages.push(`Imported ${files(result.imported)} into ${where}`);
  }
  if (job.status === "cancelled") messages.push(`${job.label} cancelled`);
  if (job.status === "failed") messages.push(`${job.label} failed: ${job.error ?? "error"}`);
  if (result.skipped > 0) {
    messages.push(`Skipped ${files(result.skipped)} already in your library`);
  }
  const [first] = result.failed;
  if (first !== undefined) {
    const more = result.failed.length - 1;
    messages.push(`Import problem: ${first}${more > 0 ? ` (and ${String(more)} more)` : ""}`);
  }
  return { messages, undoable: result.imported > 0 };
}
