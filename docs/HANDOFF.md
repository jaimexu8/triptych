# Handoff

Last updated 2026-12-01. Read with `docs/PRD.md`, which is the spec.

## Where things stand

- Milestones 1–7 are implemented against FakeDrive: library, tags/filters, Drive browse/sync/outbox/warmer/cache, archives/duplicates, projects, auto-placement, and export (image/PDF/MP4/WebM with Drive `Triptych Exports`).
- Wave 2 on `feat/export-and-project-sync` (PR #13): real video export plus per-project Drive app-data JSON sync (`triptych-project-<uid>.json`), including conflicted copies when an unpublished local edit loses.
- Tag definitions still sync as `triptych-tags.json`. Projects sync as one file each; media refs use Drive file id or local folder + checksum.
- Real Google OAuth / production Drive client is not wired yet. Tests and e2e use `FakeDrive`.

## How to continue

1. Prefer small PRs; keep `make check` green; run `make e2e` for UI flows.
2. Next product gap: real Drive OAuth client implementing `DriveClient` (including `list_appdata` / `delete_appdata`).
3. Remaining polish: folder-store read-back, large-batch background actions, local trash-at-quit decision, transcode proxy cache.

## Commands

| Command | What it does |
| --- | --- |
| `make check` | ruff, pyright, eslint, tsc, pytest, vitest |
| `make e2e` | Playwright against a throwaway fixture server |
| `make full` | check + e2e + image build |
| `./triptych dev` | Dev instance; passphrase `triptych-dev` |

## Code layout (Drive / projects)

- `server/triptych/drive/`: FakeDrive, sync, outbox, shared tag definitions, `projects_shared.py` (per-project app-data).
- `server/triptych/library/projects.py`: project CRUD; edits queue Drive publish when Drive is connected.
- `server/triptych/library/exporter.py`: image/PDF/video export.
- `web/src/projects/`: editor, player, export dialog, auto-placement UI.
- `web/e2e/`: Playwright coverage including Drive, projects, and export.

## Open follow-ups

- **Real Drive OAuth**: replace FakeDrive in production with a Google client for the full `DriveClient` protocol.
- **Local trash at quit**: container cannot reach host trash; decide launcher move vs empty-with-confirm.
- **Folder stores are written, not read**: local `.triptych/` tag mirrors still need read-back using stable tag uids from Drive app-data.
- **Large batches**: big actions should move to a background queue with progress/cancel.
- **Transcode caching**: MKV/AVI still live-transcode; PRD wants a cached proxy.
