export const TOKEN_ENV = "TRIPTYCH_E2E_TOKEN";
export const PORTS_ENV = "TRIPTYCH_E2E_PORTS";
export const DIST_DIR = "e2e/.dist";

export function workerBaseURL(): string | undefined {
  const ports = process.env[PORTS_ENV]?.split(",");
  if (ports === undefined) return undefined;
  const port = ports.at(Number(process.env.TEST_PARALLEL_INDEX ?? "0"));
  if (port === undefined) throw new Error(`no e2e server for parallel index ${String(process.env.TEST_PARALLEL_INDEX)}`);
  return `http://127.0.0.1:${port}`;
}
