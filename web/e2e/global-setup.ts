import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import type { FullConfig } from "@playwright/test";
import { DIST_DIR, PORTS_ENV, REPO_ROOT, TOKEN_ENV, WEB_ROOT } from "./servers";

const BOOT_TIMEOUT_MS = 60_000;
const STOP_TIMEOUT_MS = 5_000;

async function freePorts(count: number): Promise<number[]> {
  const probes = Array.from({ length: count }, () => createServer().listen(0, "127.0.0.1"));
  await Promise.all(probes.map((probe) => once(probe, "listening")));
  const ports = probes.map((probe) => {
    const address = probe.address();
    if (address === null || typeof address === "string") throw new Error("could not allocate a port");
    return address.port;
  });
  await Promise.all(
    probes.map(async (probe) => {
      probe.close();
      await once(probe, "close");
    }),
  );
  return ports;
}

interface Server {
  port: number;
  workDir: string;
  child: ChildProcess;
}

const liveServers: Server[] = [];
let cleanupPromise: Promise<void> | undefined;

async function startServer(port: number, token: string): Promise<Server> {
  const workDir = await mkdtemp(join(tmpdir(), "triptych-e2e-"));
  const child = spawn(
    "uv",
    [
      "run",
      "--project",
      REPO_ROOT,
      "python",
      "-m",
      "triptych.devtools.e2e",
      "--web-dist",
      DIST_DIR,
      "--port",
      String(port),
      "--token",
      token,
      "--work-dir",
      workDir,
    ],
    {
      cwd: WEB_ROOT,
      detached: true,
      stdio: ["ignore", "ignore", "inherit"],
    },
  );
  if (child.pid === undefined) {
    await rm(workDir, { recursive: true, force: true });
    throw new Error(`failed to spawn e2e server for port ${String(port)}`);
  }
  const server = { port, workDir, child };
  liveServers.push(server);
  return server;
}

interface LibraryStatus {
  indexed: number;
  pending: number;
  scanning: number;
  background_jobs: number;
}

interface DriveStatus {
  connected: boolean;
  indexed: boolean;
}

async function sessionCookie(base: string, token: string): Promise<string | undefined> {
  const res = await fetch(`${base}/api/enter?t=${token}`, { redirect: "manual" });
  return res.headers.getSetCookie()[0]?.split(";")[0];
}

async function libraryIdle(base: string, cookie: string): Promise<boolean> {
  const res = await fetch(`${base}/api/status`, { headers: { cookie } });
  if (!res.ok) return false;
  const status = (await res.json()) as LibraryStatus;
  return status.indexed > 0 && status.pending === 0 && status.scanning === 0 && status.background_jobs === 0;
}

async function driveIndexed(base: string, cookie: string): Promise<boolean> {
  const res = await fetch(`${base}/api/drive`, { headers: { cookie } });
  if (!res.ok) return false;
  const status = (await res.json()) as DriveStatus;
  return status.connected && status.indexed;
}

async function waitUntilReady({ port, child }: Server, token: string): Promise<void> {
  const base = `http://127.0.0.1:${String(port)}`;
  const deadline = Date.now() + BOOT_TIMEOUT_MS;
  let cookie: string | undefined;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`e2e server on port ${String(port)} exited with ${String(child.exitCode)}`);
    }
    try {
      cookie ??= await sessionCookie(base, token);
      if (
        cookie !== undefined &&
        (await libraryIdle(base, cookie)) &&
        (await driveIndexed(base, cookie))
      ) {
        return;
      }
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
    await delay(100);
  }
  throw new Error(`e2e server on port ${String(port)} did not finish indexing within ${String(BOOT_TIMEOUT_MS)}ms`);
}

function forceKill(child: ChildProcess): void {
  if (child.pid === undefined) return;
  if (child.exitCode !== null || child.signalCode !== null) return;
  try {
    process.kill(-child.pid, "SIGKILL");
  } catch {
    try {
      child.kill("SIGKILL");
    } catch {
      // already gone
    }
  }
}

async function stop({ workDir, child }: Server): Promise<void> {
  if (child.pid !== undefined && child.exitCode === null && child.signalCode === null) {
    const exited = once(child, "exit").then(() => undefined);
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      forceKill(child);
    }
    const result = await Promise.race([
      exited.then(() => "exited" as const),
      delay(STOP_TIMEOUT_MS, undefined, { ref: false }).then(() => "timeout" as const),
    ]);
    if (result === "timeout") {
      forceKill(child);
      await Promise.race([exited, delay(STOP_TIMEOUT_MS, undefined, { ref: false })]);
    }
  }
  await rm(workDir, { recursive: true, force: true });
}

function cleanupAll(): Promise<void> {
  cleanupPromise ??= (async () => {
    const servers = [...liveServers];
    try {
      await Promise.all(servers.map(stop));
    } finally {
      for (const server of servers) {
        const index = liveServers.indexOf(server);
        if (index >= 0) liveServers.splice(index, 1);
      }
    }
  })();
  return cleanupPromise;
}

function installSignalCleanup(): void {
  const onSignal = () => {
    void cleanupAll().finally(() => process.exit(130));
  };
  process.once("SIGINT", onSignal);
  process.once("SIGTERM", onSignal);
  process.once("beforeExit", () => {
    void cleanupAll();
  });
  process.once("exit", () => {
    for (const server of liveServers) forceKill(server.child);
  });
}

export default async function globalSetup(config: FullConfig): Promise<() => Promise<void>> {
  const token = process.env[TOKEN_ENV];
  if (token === undefined) throw new Error(`${TOKEN_ENV} is not set`);
  installSignalCleanup();
  execFileSync("npx", ["vite", "build", "--outDir", DIST_DIR, "--emptyOutDir", "--logLevel", "warn"], {
    cwd: WEB_ROOT,
    stdio: "inherit",
  });

  const ports = await freePorts(config.workers);
  const servers = await Promise.all(ports.map((port) => startServer(port, token)));
  try {
    await Promise.all(servers.map((server) => waitUntilReady(server, token)));
  } catch (error) {
    await cleanupAll();
    throw error;
  }
  process.env[PORTS_ENV] = ports.join(",");
  return cleanupAll;
}
