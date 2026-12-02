# Handoff

Last updated 2026-12-01. Read with `docs/PRD.md`, which is the spec.

## Where things stand

- Milestones 1–7 and all follow-up gaps are implemented on `main`:
  - **Real Google Drive OAuth & Drive v3 client (PR #14)**: `GoogleDriveClient` (`server/triptych/drive/google.py`) implements the full `DriveClient` protocol with quota-aware rate limiting and automatic token refresh; desktop PKCE OAuth2 (`server/triptych/drive/oauth.py`) persists encrypted credentials in `catalog.db` (`0013_drive_oauth.sql`), exposed via Settings › Google Drive and `./triptych dev --drive`. Tests and default `./triptych dev` continue using `FakeDrive`.
  - **Local folder-store read-back (PR #15)**: `.triptych/tags.db` (schema v2) writes stable `tag.uid` values and `tag_def` metadata and reads back tags and importance on scan and Drive definition sync, with `content_hash` fallback for externally moved or renamed files.
  - **Cached video transcode proxy (PR #16)**: non-browser videos (MKV/AVI, local or Drive) transcode to encrypted faststart MP4 `proxy` assets (`0014_asset_proxy.sql`) served with HTTP `Range` seeking from `/api/media/{id}/stream` and warmed for Important media.
  - **Background batch action queue (PR #17)**: large batches (50+ items or `background: true`) run chunked on `WorkQueue` (`Priority.USER_JOB`) via `BatchJobManager` with progress bars, mid-run cancel, and single-step undo.
  - **Local trash at quit (PR #18)**: `GET /api/trash/local` powers a Quit confirmation dialog; `POST /api/quit` hands off staged `.triptych/trash/` host paths via `$DATA_DIR/.quit-trash` (`0600`) for `./triptych` to move to the host OS trash and delete the handoff file immediately (or empties `.triptych/trash/` directly outside Docker). Locking preserves local trash for undo.

## Commands

| Command | What it does |
| --- | --- |
| `make check` | ruff, pyright, eslint, tsc, pytest, vitest |
| `make e2e` | Playwright against a throwaway fixture server |
| `make full` | check + e2e + slow ffmpeg tests + image build |
| `./triptych dev` | Dev instance with FakeDrive; passphrase `triptych-dev` |
| `./triptych dev --drive` | Dev instance wired for real Google Drive OAuth |

## Code layout

- `server/triptych/drive/`: `GoogleDriveClient`, PKCE OAuth (`oauth.py`), `FakeDrive`, sync, outbox, shared tag definitions, `projects_shared.py` (per-project app-data).
- `server/triptych/library/`: indexer, assets (thumb/reel/display/proxy), warmer, folder store, actions, batch jobs, archives, duplicates, projects, auto-placement, exporter.
- `web/src/library/` & `web/src/settings/`: library explorer, triage hotbar, projects editor/player/export, Google Drive OAuth & storage settings.
- `web/e2e/`: Playwright coverage across triage, Drive, archives, duplicates, projects, and export.

## Remaining manual release checks

- End-to-end smoke test against a live Google Cloud Personal-mode Desktop OAuth client on macOS and WSL 2.
- 50,000-file scale benchmark pass.
