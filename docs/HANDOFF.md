# Handoff after milestone 1

Last updated 2026-11-27. This file is the starting point for whoever builds milestone 2. Read it with `docs/PRD.md`, which is the spec.

## Where things stand

- Milestone 1 ("Library") is done. It is PR #1 (`feat/m1-library`), titled "build milestone 1: library". If that PR is merged, this file is on `main`.
- The PR body is the full record of what was built, how it was tested, and the deviations from the PRD. Read it before starting.
- Milestones 2 to 7 have not been started. No code for tags, search, undo, Drive, archives, duplicates, projects, auto-placement or export exists yet. The schema and module layout leave room for them.

## How to continue

1. Make sure PR #1 is merged, then branch from `main` as `feat/m2-tags-and-filters`.
2. Build milestone 2 as listed in the PRD's Milestones section: search language and parser, undo and redo for every action, tag management with nested and exclusive groups, importance marks, hotbar and hotkeys, trash, rename, move, bulk tagging, tag-rule filters, the other filters, and saved views.
3. Run `make check` after every change. It must stay green and under 2 minutes. Run `make full` before opening the PR.
4. Open one PR per milestone. Each PR is reviewed before merge.

## Commands

| Command | What it does |
| --- | --- |
| `make check` | ruff format and lint, pyright (strict), eslint (`--max-warnings 0`), tsc, `pytest -q`, vitest. No network, Docker or heavy ffmpeg. |
| `make full` | `make check`, the slow tests (`pytest -m slow`), `vite build`, and the production Docker image build. |
| `./triptych dev` | Dev instance with its own data in `~/Triptych-dev/<worktree>` and the fixture library. The dev vault unlocks itself. |
| `./triptych` | Real data in `~/Triptych`. Not run during milestone 1, so `~/Triptych` doesn't exist yet. |
| `./triptych stop` / `rebuild` / `reset-dev` | As in the PRD. `stop` and `rebuild` take `dev` or `--dev`. |
| `./triptych add <path>` / `remove <path>` | Add or remove a local folder in the running instance. Asks for the passphrase without echo. |
| `./triptych mount-root list` / `add <path>` / `remove <path>` | Manage the parent folders mounted into the container. |

`./triptych --help` prints the full usage. Set `TRIPTYCH_NO_BROWSER=1` to stop the launcher from opening a browser tab, and `TRIPTYCH_PASSPHRASE_FD` to pass the passphrase on a file descriptor when there is no terminal.

## Layout

- `server/triptych/`: FastAPI server.
  - `api/`: routes; `http.py` has the range response that serves from an open file descriptor.
  - `catalog/`: SQLCipher catalog and numbered SQL migrations.
  - `library/`: indexer, watcher, browse queries, per-folder tag store.
  - `media/`: probing, imaging, video.
  - `vault.py`, `blobs.py`, `session.py`: keys, encrypted blobs, lock and unlock.
  - `contained.py`: the safe way to open source files.
- `web/src/`: React UI (library views, unlock and setup screens, Settings).
- `tests/`: pytest suite, including the at-rest scan (`test_at_rest.py`) and launcher tests that need no Docker (`test_launcher.py`).
- `triptych`: the launcher, a bash script that runs on macOS bash 3.2. It drives Docker Compose (`compose.yaml`, `compose.dev.yaml`).

## Decisions made during milestone 1

These were settled in review and should not be undone without a reason.

- **Local folders and mount roots.**
  - Docker needs its mounts before unlock, but the PRD forbids readable folder paths on disk while locked. So the launcher mounts a few parent folders ("mount roots") read-write at `/host/N`: by default the home folder, plus `/Volumes` on macOS or `/mnt` on WSL.
  - `launcher.conf` (mode 0600, in a 0700 folder) holds only those parents. The list of local folders lives in the encrypted catalog's `local_folder` table.
  - Only registered folders are indexed or watched. Nothing else under a mount root is scanned.
  - The PRD still describes one mount per folder. This replaces that.
- **Opening source files.**
  - Every read of a source file goes through `contained.py`. It walks from the mount point with `O_NOFOLLOW` on every path component, then checks for a regular file with `fstat`.
  - Serving, indexing, thumbnails and reels all read from that file descriptor. ffmpeg and ffprobe get `file:/dev/fd/N`.
  - Symlinked source folders are refused when added. New file operations in milestone 2 (rename, move, trash) must use the same descriptor-based approach, never plain paths.
- **Keys.** Lock and auto-lock wipe the master key and every derived key (catalog, thumbnails, folder stores). Unlock, adding a folder and changing the passphrase share one throttle on wrong passphrases.
- **Binding.** Inside the container uvicorn binds `0.0.0.0`, because Docker can't forward to a loopback-only listener. The port is published on host `127.0.0.1` only, and every request needs the session token.
- **Selection.** A single click selects, and double-click or Enter opens, following the PRD's selection table.

## Open follow-ups

- Narrow what the container can reach before milestone 2's file operations land. Options: make the default mount roots narrower (for example `~/Pictures`, `~/Movies`, `/Volumes`), or mount read-only until rename, move and trash exist.
- Docker Desktop file sharing hung twice during milestone 1 testing, which was first blamed on a mount root under `/private/tmp`. macOS logs show a likelier cause: Docker's "access data from other apps" permission prompt was pending from 01:09 to 01:30 on 2026-11-27, which covers both forced restarts. File access through Docker's share blocks while that prompt is open. It has since been allowed, and no hang has happened after that. The launcher's `/private/tmp` warning and the matching usage text are probably unnecessary and can be removed.
- Setting up a folder's tag store (`session.py`, `library/folder_store.py`) still uses the source path after the safe check, which leaves a very narrow race. The watcher is path-based by nature, but it hands events back to the descriptor-safe indexer.
- MKV and AVI play through a live transcode with no seeking. The PRD wants a cached proxy.
- `make full` doesn't yet include the Playwright end-to-end pass or the export-versus-playback frame check.
- Zips are shown as tiles only, until milestone 4.
- A file deleted and re-created while the app runs keeps its catalog identity only if both events arrive before missing rows are purged.
- Shellcheck passes on `./triptych` but isn't part of `make check`.
- `./triptych add` against a locked instance unlocks it, which also unlocks any open browser tabs.

## Environment notes

- Docker Desktop was updated from 4.27.1 to 4.100.1 (engine 29.9.3). The old version crashed `cryptography`'s OpenSSL with `Illegal instruction` on this Mac. No `OPENSSL_armcap` workaround is in the tree, and none is needed now.
- Dev data for this worktree is in `~/Triptych-dev/m1-library/`. `./triptych reset-dev` removes it.
- `httpx2` is a dev dependency because Starlette 1.10's test client expects it.
