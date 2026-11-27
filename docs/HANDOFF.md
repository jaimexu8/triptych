# Handoff after milestone 2

Last updated 2026-11-27. This file is the starting point for whoever builds milestone 3. Read it with `docs/PRD.md`, which is the spec.

## Where things stand

- Milestone 1 ("Library") and Milestone 2 ("Tags and filters") are done.
- Milestone 2 is implemented in branch `feat/m2-tags-and-filters`.
- What was built in Milestone 2:
  - Search language grammar, AST tokenizer/parser, and indexed SQL compiler with table-driven tests (`test_search_parser.py`, `test_search_compiler.py`).
  - Hierarchical tag groups with arbitrary nesting (`parent_id`) and mutual exclusivity enforcement (`exclusive=True`).
  - Pinned tags (slots 1–9) and hotbar integration.
  - Multi-source importance marks (direct, tag-implied, group-implied, folder-implied) with reason tracking.
  - Descriptor-based contained file operations (`rename`, `batch-rename` with `{name}`, `{date}`, `{n:03}` patterns, `move`, `trash`, and `new_folder`) avoiding symlink traversals.
  - Transactional action logging with batch IDs and full undo/redo engine (`Ctrl+Z`, `Ctrl+Y`) covering all operations.
  - Visual filter panel (tags, media type, orientation, dimensions, duration, size, untagged, importance) and saved views (`saved_view` table and sidebar list).
  - Docker container mount hardening: default mounts narrowed strictly to `$HOME/Downloads` (plus fixture library in dev).
- Milestone 3 ("Drive integration") has not been started. Drive OAuth, cloud-only/cached/synced status, Drive catalog synchronization, and the encrypted blob store are ready to be built.

## How to continue

1. Ensure the Milestone 2 PR is reviewed and merged into `main`.
2. Branch from `main` as `feat/m3-drive-integration`.
3. Follow `docs/PRD.md` sections on Google Drive, OAuth flow, blob store, and synchronization.
4. Run `make check` after every change. It must stay green and under 2 minutes. Run `make full` before opening the PR.
5. Open one PR per milestone.

## Commands

| Command | What it does |
| --- | --- |
| `make check` | ruff format and lint, pyright (strict), eslint (`--max-warnings 0`), tsc, `pytest -q`, vitest. No network, Docker or heavy ffmpeg. Under 2 minutes. |
| `make full` | `make check`, the slow tests (`pytest -m slow`), `vite build`, and the production Docker image build. |
| `./triptych dev` | Dev instance with its own data in `~/Triptych-dev/<worktree>` and the fixture library. Unlocks with dev passphrase `triptych-dev`. |
| `./triptych` | Real data in `~/Triptych`. Never run this during feature development. |
| `./triptych stop` / `rebuild` / `reset-dev` | Container management (`stop` and `rebuild` take `dev` or `--dev`). |

## Code Layout

- `server/triptych/`: FastAPI application and backend libraries.
  - `api/`:
    - `app.py`: Application entrypoint, auth cookie middleware, session routes.
    - `http.py`: Range requests and descriptor streaming.
    - `routes_library.py`: Browse, keys, selection summary, asset delivery.
    - `routes_settings.py`: Settings, mount roots, local folders.
    - `routes_tags.py`: Tag CRUD, tag groups, pinned tags, bulk tagging, importance.
    - `routes_actions.py`: File actions (rename, batch rename, move, trash, new folder), action history, undo/redo, saved views.
  - `catalog/`:
    - `db.py`: SQLCipher connection, transaction context managers, natural keys, rank hashing.
    - `migrations/`: Numbered SQL migrations (`0001_initial.sql`, `0002_tags_and_filters.sql`).
  - `library/`:
    - `search_parser.py`: Query language AST tokenizer and recursive descent parser.
    - `search_compiler.py`: AST to SQL query compiler with parameter bindings.
    - `tags.py`: Tag and tag group business logic, exclusivity, importance inference.
    - `actions.py`: Descriptor-contained file operations, batch rename pattern formatter, undo/redo state restoration.
    - `indexer.py`: Directory scanner, file metadata extractor, watcher event coordinator.
    - `watcher.py`: Watchdog observer wrapping local folder roots.
    - `folder_store.py`: Per-folder encrypted `.triptych` tag stores.
  - `contained.py`: Descriptor-based path containment (`O_NOFOLLOW`, descriptor file operations).
  - `media/`: Probing, image transformations, video frame extractions.
  - `vault.py`, `blobs.py`, `session.py`: Key derivation (Argon2id), encrypted vault, lifecycle state.
- `web/src/`: React 19 frontend.
  - `library/`:
    - `Home.tsx`: Main library view (grid/list, selection, hotkeys, search bar).
    - `FilterPanel.tsx`: Visual rule builder drawer.
    - `FileModals.tsx`: Dialogs for inline rename, batch rename with live preview, and new folder.
    - `SavedViews.tsx`: Sidebar list for saved views.
    - `Hotbar.tsx`: Bottom action bar with pinned tag slots and auto-advance toggle.
    - `FocusView.tsx`: Fullscreen media viewer.
    - `Toast.tsx`: Notification toast for undo/redo actions.
  - `settings/`: Settings modal for local folders, tags storage, and general preferences.
- `tests/`: Pytest suite (includes unit tests, undo engine tests, parser tables, and `test_at_rest.py`).

## Decisions made during milestone 2

These were settled in milestone 2 review and should not be undone without a reason:

- **Narrow mount roots & GUI folder management**:
  - The container's default filesystem access is narrowed strictly to `$HOME/Downloads` (plus fixture library in dev mode).
  - Folder additions are performed through the Settings GUI rather than open CLI commands.
- **Descriptor-based operations & containment**:
  - Every file mutation (inline rename, batch rename, move, new folder, trash) strictly uses directory file descriptors with `O_NOFOLLOW` in `contained.py`. Symlinks are refused.
  - Folder store initialization uses safe descriptors, closing the prior path-based race window.
- **Watcher and action atomicity**:
  - File operations update the catalog within atomic transactions alongside `log_action` entries so watchdog filesystem events do not race with database updates.
  - `indexer._move_file` checks whether destination paths are already registered by action logs before attempting deletions.
- **Search grammar**:
  - Query syntax supports boolean operators (`AND`, `OR`, `NOT`, `-`), grouping parentheses, and explicit field prefixes (`tag:`, `group:`, `type:`, `ext:`, `width:`, `height:`, `duration:`, `size:`, `is:important`, `is:untagged`). Unprefixed terms match names via FTS.
- **Exclusive tag groups**:
  - Tag groups with `exclusive=1` enforce single-tag selection: assigning any tag in the group unassigns all sibling tags in that group on the target items.
- **Undo / Redo model**:
  - All mutating actions record both `before_state` and `after_state` in `action_log`. Undoing an action restores the prior state and flips `undone=1`, while redo re-applies the action. Undo/redo applies to tags, importance, file renames, batch renames, folder creation, moves, and trash.

## Open follow-ups for milestone 3

- **Google Drive Integration**: Build OAuth authentication flow, incremental change polling, Drive file sync states (`cloud`, `cached`, `synced`), and the encrypted blob store.
- **Transcode Caching**: MKV and AVI currently play via live transcode. PRD specifies a cached proxy for smooth seeking.
- **Zip Archive Handling**: Zip files are displayed as tiles; archive inspection and extraction land in Milestone 4.
- **End-to-end browser tests**: Add Playwright test coverage to `make full`.
