# Central server architecture

Status: phases 0–5 built and running on `diddy` since 2026-12-11. Phase 6 (moving your data over) is yours; phase 7 was not built.

## As built

Where the build differs from the plan below:

- **Server mode is a launcher mode, not a replacement.** `./triptych serve` runs the server; plain `./triptych` and `./triptych dev` keep the per-launch token for single-computer use. `Config.serve` switches the request guard (`server/triptych/api/app.py`).
- **Sessions:** `AppState.sign_in()` and `setup_session()` create in-memory browser sessions; `lock()` clears them all (`server/triptych/session.py`). Session labels come from the User-Agent ("Mac", "Windows"); renaming them in Settings was not built.
- **Live lock:** `GET /api/events` (Server-Sent Events) pushes state changes from `AppState.changes` (`server/triptych/notify.py`). The 5 s `/api/session` poll stays as the fallback for a server restart. Through Caddy, the other device showed the unlock screen 69 ms after a lock.
- **Jobs:** no new registry. Batch jobs and export jobs gained an `origin`, set from the request's session (`server/triptych/request_origin.py`), and running exports join `active_jobs` in `/api/status`, so the existing status bar shows every job on every device. "Last active device" in Settings was not built.
- **Resume:** extractions are recorded in `pending_extract` (migration `0022_job_origin.py`) and resumed on unlock, reusing the Drive folder they started and skipping files already there. A cancel by the user clears the record.
- **Quit:** removed in server mode; Settings has Empty trash (`POST /api/trash/local/empty`).
- **Proxy:** `docker/proxy` (Caddy 2.11.9 with the Porkbun DNS plugin). Secrets and the domain live in `~/.config/triptych/porkbun.env` and `proxy.env`, outside the repo. Start it with `docker compose -f docker/proxy/compose.yaml up -d`.
- **Resources:** the server container has a 4 GB memory limit (`TRIPTYCH_MEM_LIMIT` overrides it).

Triptych moves from "one server per computer" to one always-on server on `diddy` (the headless Debian machine). The MacBook and the Windows PC (via its browser; WSL no longer runs Triptych) become browser clients at `https://triptych.jaimexu.dev`, reachable only from devices on the tailnet.

## Requirements

1. One server, on 24/7, holding the only vault, catalog, and full encrypted copy of Drive. Drive stays the shared backup and sync target.
2. The passphrase belongs to the server. Devices have no vault and no passphrase of their own.
3. One device is normally connected, but a second can connect at the same time and must see the same state.
4. Locking from either device locks the server. When locked, everything on disk is encrypted and no decryption key is held in memory.
5. The server has no keyboard or mouse. It locks when no connected device has reported input within the auto-lock limit.
6. The server runs every task (extract, archive, export, thumbnails, sync). Clients never process library files.
7. A task started from one device shows on every connected device, with its progress and the device that started it.
8. `triptych.jaimexu.dev` resolves and works only for devices on the tailnet.

## What already exists and is kept

The current design already puts every bit of processing in the server, so this is mostly a change to deployment, auth, and session handling, not a rewrite of the library.

| Need | Already there | Where |
| --- | --- | --- |
| Server-side processing | Extraction, archiving, export, thumbnails, proxies all run in the server process | `library/archives.py`, `library/exporter.py`, `jobs.py` |
| Full local copy of Drive | Local Sync "everything" keeps encrypted copies in the vault; extraction reads the vault copy before falling back to Drive | `drive/downloader.py`, `library/archives.py:149` |
| Encrypted at rest | SQLCipher catalog, AES-GCM blobs, mtimes flattened on lock | `session.py` `lock()`, `_settle_disk()` |
| Sync while locked without the key | Locked sync writes with a public sealing key only; the secret key is wiped | `session.py` `_prepare_locked_sync()`, `blobs.py` `SealedWriter` |
| Idle lock driven by client input | Browser posts `/api/activity` on input (every 30 s at most); server checks every `IDLE_CHECK_S` and locks after `auto_lock_minutes` | `web/src/activity.ts`, `api/app.py` `idle_loop`, `session.py` `check_idle()` |
| Jobs visible to any client | Job and sync state live in the server; clients poll `/api/session` every 5 s and refetch on `generation` change | `web/src/App.tsx`, `session.py` `bump()` |
| Resumable exports | Interrupted exports resume after unlock | `exporter.py` `resume_export_jobs()` |

## Target topology

```
MacBook (browser) ─┐
                   ├─ tailnet (WireGuard) ─▶ diddy 100.101.53.86 :443
Windows (browser) ─┘                           │  tailscale serve --tcp 443
                                               ▼
                                     Caddy 127.0.0.1:8443  (TLS for triptych.jaimexu.dev,
                                               │            Let's Encrypt via DNS-01, Porkbun)
                                               ▼
                                     Triptych 127.0.0.1:8010  (Docker, restart: unless-stopped)
                                               │
                         ~/Triptych (catalog, settings)   vault blobs   ──sync──▶ Google Drive
```

Nothing listens on a LAN or public interface. Tailscale forwards tailnet port 443 to Caddy on loopback, and Caddy proxies to Triptych on loopback.

## 1. Network, domain, and TLS

**DNS.** One public record at Porkbun, `triptych.jaimexu.dev  A  100.101.53.86`. No AAAA record: clients reach `diddy` over its tailnet IPv4 address.

This is a tailnet address. Off the tailnet the name resolves but the address is unroutable, so nothing connects. Two things become public, and neither grants access: the record itself and, through Certificate Transparency logs, the hostname. If the hostname should stay out of CT logs, issue a wildcard `*.jaimexu.dev` certificate instead. Default: per-host certificate.

**TLS.** Caddy with the `caddy-dns/porkbun` plugin gets and renews a Let's Encrypt certificate through the DNS-01 challenge, so Let's Encrypt never has to reach the server. It runs as a second service in `compose.yaml` with `network_mode: host`, listening on `127.0.0.1:8443`. The Porkbun API key goes in a Docker secret file (mode 600), not in the repo or the environment. New dependency: Caddy, chosen for automatic DNS-01 renewal with a maintained Porkbun plugin.

**Tailscale.**

- `sudo tailscale serve --bg --tcp 443 tcp://127.0.0.1:8443` forwards raw TCP, so Caddy terminates TLS for the custom name. The serve config persists across reboots. `tailscale serve`'s own HTTPS can't issue certificates for custom domains, which is why it forwards TCP instead.
- Tailnet ACL (admin console), so only your own devices reach the port, including if the tailnet later gains shared or tagged nodes. The `dgx` node shared in from another account can't reach `diddy` today, and the ACL keeps it that way explicitly:

  ```json
  {
    "grants": [
      { "src": ["autogroup:member"], "dst": ["autogroup:self"], "ip": ["*"] }
    ],
    "ssh": [
      { "action": "check", "src": ["autogroup:member"], "dst": ["autogroup:self"], "users": ["autogroup:nonroot"] }
    ]
  }
  ```

  Replace `autogroup:member` with your login if other people are ever invited.
- Key expiry is already disabled for `diddy`. `jaime-pc` is offline right now and needs to be signed in to Tailscale for Windows. WSL itself doesn't need Tailscale, because the Windows browser is the client.

**App hardening for the proxy.**

- Triptych keeps binding `127.0.0.1`. It rejects any request whose `Host` isn't `triptych.jaimexu.dev` (or `127.0.0.1:<port>` for the dev instance), which blocks DNS rebinding.
- State-changing requests must carry an `Origin` of `https://triptych.jaimexu.dev`.
- `X-Forwarded-*` headers are trusted only from loopback.

## 2. Always-on service

- New launcher mode `./triptych serve` starts the existing image as a compose service with `restart: unless-stopped` and fixed mounts (data dir, blob dir, mount roots). Docker is already enabled at boot, and `sleep.target` is already masked. The interactive `./triptych` and `./triptych dev` stay for development.
- The per-launch `TRIPTYCH_TOKEN` and the `/api/enter?t=` handoff are removed in serve mode (see section 3).
- **Quit becomes Lock.** A client can never stop the server. "Empty trash" becomes its own action instead of a step of Quit. `/api/quit` is removed from serve mode.
- **After a reboot or update the server starts locked.** This follows from requirement 4, since no key survives on disk. Open the site from either device and unlock. Locked sync keeps downloading in the meantime.
- **Resources:** 16 cores, 14 GiB RAM (about 10 GiB in use alongside Jellyfin, Minecraft, MariaDB and others), 829 GB free. The container gets a memory limit, and the existing Performance setting caps FFmpeg and worker parallelism so exports don't starve the other services.

## 3. Authentication and the passphrase

Access needs both tailnet membership (the network layer) and the passphrase (the app layer).

- **Setup happens once, on the server.** While no vault exists, the setup screen asks for a one-time setup code that `./triptych serve` prints to the server's log (`docker logs`). That way the first device to load the page can't pick the passphrase without access to `diddy`. After setup the passphrase can only be changed from Settings by someone who knows the current one.
- **Every browser signs in with the passphrase.** A correct passphrase creates a session: a random 256-bit id held only in server memory and sent as the cookie `__Host-triptych_session` (`Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`).
  - Server locked: the passphrase unlocks the server and creates the session.
  - Server already unlocked (the second-device case): the passphrase is verified with Argon2id against the vault header without reopening anything, and a new session is created. Being on the tailnet is never enough to see an unlocked library.
- Sessions are a set in `AppState`. **Lock clears every session**, and so does a restart. The existing attempt throttling (`FREE_ATTEMPTS`, `THROTTLE_STEP_S`) applies to both paths.
- The session id is never logged and never appears in a URL.
- When the device signs in, the session gets a label from its User-Agent ("MacBook", "Windows"), which can be renamed in Settings. The label is used for job attribution (section 6).

## 4. Locking across devices

- `POST /api/lock` from any session locks the server: services close, keys are wiped, disk mtimes are settled, and all sessions are dropped. The existing `lock()` already does everything except dropping sessions.
- **Push instead of poll.** A new `GET /api/events` Server-Sent Events stream replaces the 5 s `/api/session` poll. It carries lock, unlock, generation, and job events. On `locked`, every client:
  - clears its in-memory media, the preload cache (`library/preload.ts`), and its object URLs,
  - drops to the unlock screen at once.
  The stream closes when the session is dropped, so a client that misses the event still sees a 403 on its next request and locks.
- **What stays encrypted when locked:**
  - On disk: catalog, thumbnails, vault blobs, folder stores, logs, the locked-sync journal (sealed records). No change.
  - In server memory: no secret key. Locked sync holds only the public sealing key and the Drive OAuth client. The Drive access and refresh tokens do stay in memory during locked sync. They grant Drive access but no access to the vault. Turning off "sync while locked" removes them too. Default: keep syncing, as today.
  - On clients: responses stay `Cache-Control: no-store`, so nothing goes to the browser's disk cache, and lock clears what was held in memory.
- **Running jobs at lock time.** Lock does not wait for jobs, because waiting would keep the key in memory past the idle limit. Jobs stop and resume after the next unlock: exports already resume, and extraction gets the same treatment (phase 5). The lock dialog shows which jobs will pause.

## 5. Idle lock with a headless server

The existing mechanism already counts input from any client, because every client's `/api/activity` calls `touch()` on the same `AppState`. Changes:

- Count activity only from authenticated sessions, and keep a per-session last-input time so Settings can show which device was last active.
- Only real input counts (`keydown`, `pointerdown`, `pointermove`, `wheel`, `touchstart`), as today. The SSE connection, open tabs, background tabs, and running jobs don't count, so an idle open tab can't keep the server unlocked.
- The server lock fires when `now - max(last input over all sessions) >= auto_lock_minutes`. The default stays 5 minutes (range 1–240).
- Report input as soon as it happens when the last report is older than 30 s, instead of waiting for the next 30 s tick, so an idle lock never fires right after the user acts.

## 6. Task execution and visibility

**The server always executes.** Every task endpoint (`/api/archives/extract`, archive, export, batch rename, duplicates, uploads to Drive) already runs in the server, so no routing logic is needed. The rule in this design is that the web client never processes library files, and there is no code path where it does.

**Client-side processing: not planned.** It is technically possible, but the costs outweigh the gains:

- After this change, clients hold no library files. The only files "local on the client" are ones outside Triptych, such as a zip in the Mac's Downloads folder. For those, uploading the zip as one stream and extracting on the server is faster than extracting in the browser and uploading many files.
- A client worker (the same image in a `worker` mode that pulls jobs from the server) would need its own auth, a way to write vault blobs without holding the vault key (so it would send plaintext over TLS for the server to seal), job leasing, and failure handling. That's a lot of machinery for a LAN where the 16-core server is the stronger machine.
- If the server ever turns out to be CPU-bound, measure first, then revisit the worker in phase 7.

**One job registry, shown everywhere.** A new `Jobs` service in the server replaces the separate progress sources (batch jobs, export status, outbox counts, sync progress). It tracks:

- `id`, `kind` (extract, archive, extract+archive, export, upload, sync), `title`
- `origin` (the session label, or "server" for background work)
- `state` (queued, running, paused-by-lock, done, failed, cancelled) and `progress` (done/total, bytes, ETA)
- `started_at`, `result` (folder or file to open)

Jobs persist in the catalog so paused jobs survive lock and restart. Every change goes out on `/api/events`. The status bar shows running jobs on every connected device, the History or Activity panel lists recent ones, and each job shows where it was started ("Extracting Trip.zip, started on MacBook, 312 of 1,040"). Any session can cancel any job.

## 7. Clients, files, and Drive

- **Uploads and downloads** keep working over HTTP: drag and drop, the Upload button, and Download (streamed zip).
- **Local folders** mean folders on `diddy` (or drives mounted on it). Mac-only folders get uploaded, and the Settings copy says this.
- **Drive OAuth.** The redirect URI becomes `https://triptych.jaimexu.dev/api/drive/oauth/callback`. That needs a "Web application" OAuth client in Google Cloud with the URI registered. The browser does the redirect, so Google never has to reach the server. The existing refresh token on any one computer can't be reused, since each install has its own encrypted record, so Drive is connected once on the server.
- **Per-computer settings** (cache size, pinned folders, data location) now have exactly one computer. Settings stored on Drive keep working unchanged.

## 8. Migration from per-device installs

1. Bring up the server (phases 0–3) and set it up with **the same passphrase** used today. That passphrase protects local folders' tags (PRD, "Multiple computers").
2. Connect Drive on the server and set Local Sync to "everything". Tags, favorites, projects and views come from Drive. The catalog rebuilds.
3. Before stopping the Mac and WSL instances, let each one's outbox drain to Drive (status bar shows 0 waiting).
4. Stop the old instances. Their `~/Triptych` folders and the WSL vault on `/mnt/d` can be deleted once the server has finished syncing. Delete them by hand; the plan does not automate it.

## 9. Phases

Each phase ends with `make check` green plus the listed checks.

| Phase | Work | Checks |
| --- | --- | --- |
| 0. Network | DNS records, Caddy service, Porkbun secret, `tailscale serve --tcp 443`, tailnet ACL | `curl -I https://triptych.jaimexu.dev` works from the Mac on the tailnet, and fails from a device with Tailscale off; `ss -ltn` shows nothing on 0.0.0.0:443 or 8010 |
| 1. Service mode | `./triptych serve`, compose service with restart policy, Quit becomes Lock, Empty trash as its own action, memory limit | Reboot `diddy` and it comes back locked and reachable; `uv run pytest tests/test_launcher.py` |
| 2. Auth | Passphrase sessions, remove the token handoff in serve mode, setup code, `Host` and `Origin` checks, `__Host-` cookie | pytest: wrong `Host` gets 400, missing `Origin` on POST gets 403, an unlocked server still needs the passphrase from a new client, throttling covers the second-device path |
| 3. Cross-device lock | Session set cleared on lock, `/api/events` SSE, client cache clearing, per-session activity, idle lock across sessions | pytest with two sessions: lock from A drops B; idle lock fires only when both are idle; `tests/test_at_rest.py` after lock; Playwright with two browser contexts: lock in one, the other shows the unlock screen within 1 s |
| 4. Job registry | `Jobs` service, persisted jobs, origin labels, status bar and panel on all clients, cancel from any session | Playwright: start an extraction in context A, see it with progress and origin in context B, cancel from B |
| 5. Resume across lock | Extraction resumes after unlock without duplicating files; the lock dialog lists the jobs that will pause | pytest: lock mid-extraction, unlock, extraction finishes with no duplicate or missing entries |
| 6. Migration | Follow section 8 on the real data; update `README.md` and `docs/PRD.md` ("Multiple computers", "Windows and WSL specifics") | Mac and Windows both use the server; the old instances are stopped |
| 7. Optional | Client worker, only if measurements show the server is CPU-bound | Benchmark first |

## 10. Steps that need you

These need your accounts or root on `diddy`, so they can't be done from the repo:

1. Porkbun: create the A record above, and an API key with API access turned on for `jaimexu.dev` (used only by Caddy for DNS-01).
2. `sudo tailscale serve --bg --tcp 443 tcp://127.0.0.1:8443` on `diddy` (or `sudo tailscale set --operator=$USER` once, so it can be run without sudo).
3. Tailscale admin console: apply the ACL above.
4. Sign in to Tailscale on the Windows PC.
5. Google Cloud: create a "Web application" OAuth client with the redirect URI from section 7.

## Defaults chosen

These can be changed before work starts:

- Per-host certificate rather than wildcard (the hostname shows up in CT logs).
- Sync while locked stays on (the Drive tokens stay in memory, the vault key does not).
- Lock pauses running jobs instead of waiting for them.
- No client-side processing.
- Auto-lock stays at 5 minutes.
