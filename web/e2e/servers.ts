import { fileURLToPath } from "node:url";

export const TOKEN_ENV = "TRIPTYCH_E2E_TOKEN";
export const PORTS_ENV = "TRIPTYCH_E2E_PORTS";

const webRoot = fileURLToPath(new URL("..", import.meta.url));
export const WEB_ROOT = webRoot;
export const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
export const DIST_DIR = fileURLToPath(new URL("./.dist", import.meta.url));

export function workerBaseURL(): string | undefined {
  const raw = process.env[PORTS_ENV];
  if (raw === undefined || raw === "") return undefined;
  const ports = raw.split(",").filter((port) => port !== "");
  if (ports.length === 0) return undefined;
  const port = ports.at(Number(process.env.TEST_PARALLEL_INDEX ?? "0"));
  if (port === undefined) throw new Error(`no e2e server for parallel index ${String(process.env.TEST_PARALLEL_INDEX)}`);
  return `http://127.0.0.1:${port}`;
}
