import { type ChildProcess, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { type Browser, type Page, expect, test } from "@playwright/test";
import { DIST_DIR, REPO_ROOT, WEB_ROOT } from "./servers";

const PASSPHRASE = "server-mode-passphrase";
const SETUP_CODE = "TEST-CODE-2345";
const MAC_UA =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const WINDOWS_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";

interface ServeServer {
  base: string;
  child: ChildProcess;
  workDir: string;
}

async function freePort(): Promise<number> {
  const probe = createServer().listen(0, "127.0.0.1");
  await once(probe, "listening");
  const address = probe.address();
  probe.close();
  await once(probe, "close");
  if (address === null || typeof address === "string")
    throw new Error("could not allocate a port");
  return address.port;
}

async function startServeServer(extra: string[]): Promise<ServeServer> {
  const port = await freePort();
  const workDir = await mkdtemp(join(tmpdir(), "triptych-serve-e2e-"));
  const child = spawn(
    "uv",
    [
      "run",
      "--project",
      REPO_ROOT,
      "python",
      "-m",
      "triptych.devtools.e2e",
      "--serve",
      "--web-dist",
      DIST_DIR,
      "--port",
      String(port),
      "--token",
      "unused",
      "--work-dir",
      workDir,
      ...extra,
    ],
    { cwd: WEB_ROOT, detached: true, stdio: ["ignore", "ignore", "inherit"] },
  );
  const base = `http://127.0.0.1:${String(port)}`;
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null)
      throw new Error(
        `server-mode e2e server exited with ${String(child.exitCode)}`,
      );
    try {
      const res = await fetch(`${base}/api/session`);
      if (res.ok) return { base, child, workDir };
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
    await delay(100);
  }
  throw new Error("server-mode e2e server did not start");
}

async function stopServeServer(server: ServeServer | undefined): Promise<void> {
  if (server === undefined) return;
  const { child, workDir } = server;
  if (child.pid !== undefined && child.exitCode === null) {
    const exited = once(child, "exit").then(() => true);
    process.kill(-child.pid, "SIGTERM");
    const stopped = await Promise.race([
      exited,
      delay(5_000).then(() => false),
    ]);
    if (!stopped) process.kill(-child.pid, "SIGKILL");
  }
  await rm(workDir, { recursive: true, force: true });
}

async function device(
  browser: Browser,
  base: string,
  userAgent: string,
): Promise<Page> {
  const context = await browser.newContext({ baseURL: base, userAgent });
  return context.newPage();
}

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  const input = page.locator("input#passphrase");
  await expect(input).toBeVisible();
  await input.pressSequentially(PASSPHRASE, { delay: 5 });
  await expect(page.getByRole("button", { name: "Lock", exact: true })).toBeVisible();
}

test.describe("one server, two devices", () => {
  let server: ServeServer | undefined;

  test.beforeAll(async () => {
    server = await startServeServer(["--passphrase", PASSPHRASE]);
  });

  test.afterAll(async () => {
    await stopServeServer(server);
  });

  test("a second device signs in, and locking either one locks both at once", async ({
    browser,
  }) => {
    if (server === undefined) throw new Error("server did not start");
    const mac = await device(browser, server.base, MAC_UA);
    const windows = await device(browser, server.base, WINDOWS_UA);

    await signIn(mac);
    await windows.goto("/");
    await expect(windows.locator("input#passphrase")).toBeVisible();
    await signIn(windows);
    await expect(mac.getByRole("button", { name: "Quit" })).toHaveCount(0);

    await windows.getByRole("button", { name: "Lock", exact: true }).click();

    await expect(windows.locator("input#passphrase")).toBeVisible();
    await expect(mac.locator("input#passphrase")).toBeVisible({ timeout: 2_000 });

    await signIn(mac);
    await expect(windows.locator("input#passphrase")).toBeVisible();
    await mac.getByRole("button", { name: "Lock", exact: true }).click();
    await expect(mac.locator("input#passphrase")).toBeVisible();
  });

  test("a job started on one device shows on the other with where it came from", async ({
    browser,
  }) => {
    if (server === undefined) throw new Error("server did not start");
    const mac = await device(browser, server.base, MAC_UA);
    const windows = await device(browser, server.base, WINDOWS_UA);
    await signIn(mac);
    await signIn(windows);
    await mac.route("**/api/status", async (route) => {
      const response = await route.fetch();
      const body = (await response.json()) as Record<string, unknown>;
      body.active_jobs = [
        {
          id: "export-1",
          kind: "export",
          label: "Exporting Trip",
          status: "running",
          done: 40,
          total: 100,
          batch_id: null,
          error: null,
          result: null,
          origin: "Windows",
          created_at: 0,
          updated_at: 0,
        },
      ];
      await route.fulfill({ response, json: body });
    });

    await expect(mac.locator(".statusbar")).toContainText(
      "Exporting Trip, started on Windows: 40%",
    );
    await mac.getByRole("button", { name: "Lock", exact: true }).click();
  });
});

test.describe("first-run setup on the server", () => {
  let server: ServeServer | undefined;

  test.beforeAll(async () => {
    server = await startServeServer(["--setup-code", SETUP_CODE]);
  });

  test.afterAll(async () => {
    await stopServeServer(server);
  });

  test("setup asks for the code the server printed", async ({ browser }) => {
    if (server === undefined) throw new Error("server did not start");
    const mac = await device(browser, server.base, MAC_UA);
    await mac.goto("/");
    await expect(
      mac.getByRole("heading", { name: "Create a passphrase" }),
    ).toBeVisible();
    await mac.getByLabel("Passphrase", { exact: true }).fill(PASSPHRASE);
    await mac.getByLabel("Type it again").fill(PASSPHRASE);
    const create = mac.getByRole("button", { name: "Create passphrase" });
    await expect(create).toBeDisabled();

    await mac.getByLabel("Setup code").fill("WRONG-CODE");
    await create.click();
    await expect(mac.getByText("The setup code is wrong.")).toBeVisible();

    await mac.getByLabel("Setup code").fill(SETUP_CODE.toLowerCase());
    await create.click();
    await expect(mac.getByRole("button", { name: "Lock", exact: true })).toBeVisible();

    const windows = await device(browser, server.base, WINDOWS_UA);
    await windows.goto("/");
    await expect(windows.locator("input#passphrase")).toBeVisible();
    await expect(
      windows.getByRole("heading", { name: "Create a passphrase" }),
    ).toHaveCount(0);
  });
});
