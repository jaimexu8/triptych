# Handoff after milestone 2

Last updated 2026-11-30. This file is the starting point for whoever builds milestone 3. Read it with `docs/PRD.md`, which is the spec.

## Where things stand

- Milestone 1 ("Library") and Milestone 2 ("Tags and filters") are done and merged into `main`.
- Milestone 3 ("Google Drive") has not been started.
- Milestone 2 covers: the search language, tag management with nested and exclusive groups, importance from four sources (file, folder and everything under it, tag or group rule, saved view), the hotbar with favorites 1–9, remappable hotkeys with a `?` cheat sheet, rename and batch rename, move, copy, cut/copy/paste, drag and drop, trash, a right-click menu, select-all over the whole view, bulk tagging with all/some chips, filters, saved views, and undo/redo for every action with a History panel.

### Fixed in the completion pass

The first milestone 2 PR passed `make check` but had never been driven in a browser against the real server. The completion pass found and fixed:

- Undo: tag and importance changes were never logged; folder rename and folder trash failed on undo; redo could not recreate folders; one stale file aborted a whole batch; concurrent undo requests undid the same step twice (mutating actions are now serialized on `Services.edits`).
- API contracts: `GET /api/tag-groups` was missing, which silently stopped favorites, sidebar tags and saved views from loading; batch rename preview fields, history fields, tag create, merge and the importance reason did not match what the UI read. Each action now has one route and one response shape.
- Selection: actions after select-all acted on the exception list instead of the view. The server now resolves select-all (`POST /api/selection/resolve`).
- Layout: the hotbar wrapper widened the sidebar column so the grid showed one column.
- Watcher races: the indexer recreated folders the app had just renamed and purged trashed files that undo could still restore.

## How to continue

1. Branch from `main` as `feat/m3-drive-integration`.
2. Follow `docs/PRD.md` sections on Google Drive, the warmer, the encrypted vault and multiple computers.
3. Run `make check` after every change. It must stay green and under 2 minutes (about 25 s now). Run `make full` before opening the PR; it needs Docker running and Google Chrome installed.
4. Drive new UI in the browser, not only through unit tests: add a Playwright test in `web/e2e/` for each user-facing flow.
5. Open one PR per milestone.

## Commands

| Command | What it does |
| --- | --- |
| `make check` | ruff format and lint, pyright (strict), eslint (`--max-warnings 0`), tsc, `pytest -q`, vitest. No network, Docker or heavy ffmpeg. Under 2 minutes. |
| `make full` | `make check`, `vite build`, the Playwright browser tests, the slow tests (`pytest -m slow`), and the production Docker image build. |
| `make e2e` | Only the browser tests. Starts a throwaway server on a fixture library (`triptych.devtools.e2e`) and drives your installed Google Chrome. |
| `./triptych dev` | Dev instance with its own data in `~/Triptych-dev/<worktree>` and the fixture library. Unlocks with dev passphrase `triptych-dev`. |
| `./triptych` | Real data in `~/Triptych`. Never run this during feature development. |
| `./triptych stop` / `rebuild` / `reset-dev` | Container management (`stop` and `rebuild` take `dev` or `--dev`). |

## Code Layout

- `server/triptych/`: FastAPI application and backend libraries.
  - `api/`:
    - `app.py`: Application entrypoint, auth cookie middleware, session routes.
    - `http.py`: Range requests and descriptor streaming.
    - `routes_library.py`: Browse, keys, selection summary and resolve, asset delivery.
    - `routes_settings.py`: Settings, mount roots, local folders.
    - `routes_tags.py`: Tag CRUD, tag groups, pinned tags, bulk tagging, importance.
    - `routes_actions.py`: File actions (rename, batch rename, move, copy, trash, new folder), action history, undo/redo, saved views.
  - `catalog/`:
    - `db.py`: SQLCipher connection, transaction context managers, natural keys, rank hashing.
    - `migrations/`: Numbered SQL migrations (`0001` to `0003`).
  - `library/`:
    - `search_parser.py`: Query language AST tokenizer and recursive descent parser.
    - `search_compiler.py`: AST to SQL query compiler with parameter bindings.
    - `tags.py`: Tag and tag group business logic, exclusivity, importance inference.
    - `actions.py`: Every mutating action (file operations, tags, importance) and the undo/redo engine. Public functions take `Services.edits` so concurrent requests can't interleave.
    - `indexer.py`: Directory scanner, file metadata extractor, watcher event coordinator.
    - `watcher.py`: Watchdog observer wrapping local folder roots.
    - `folder_store.py`: Per-folder encrypted `.triptych` tag stores.
  - `contained.py`: Descriptor-based path containment (`O_NOFOLLOW`, descriptor file operations).
  - `media/`: Probing, image transformations, video frame extractions.
  - `vault.py`, `blobs.py`, `session.py`: Key derivation (Argon2id), encrypted vault, lifecycle state.
  - `devtools/`: Fixture library builder and the throwaway server for browser tests (`e2e.py`).
- `web/src/`: React 19 frontend.
  - `library/`:
    - `Home.tsx`: Library screen state: navigation, selection, actions, hotkey dispatch, clipboard, drag and drop, context menu.
    - `keymap.ts`: Hotkey actions, default bindings, and user overrides from the `hotkeys` setting.
    - `Chrome.tsx`: Top bar, sidebar, hotbar, status bar.
    - `Grid.tsx`, `Tile.tsx`, `ListView.tsx`, `itemEvents.ts`: Virtualized views and shared click, drag and drop handlers.
    - `FileModals.tsx`: Rename, batch rename, move/copy picker, new folder, history, confirm and cheat sheet dialogs.
    - `FilterPanel.tsx`, `TagPicker.tsx`, `FocusView.tsx`, `Toast.tsx`.
  - `settings/`: Settings page, `TagsSection.tsx` (tag and group editor) and `HotkeysSection.tsx`.
- `web/e2e/`: Playwright browser tests of the core flows.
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
  - All mutating actions record both `before_state` and `after_state` in `action_log`. Undoing an action restores the prior state and flips `undone=1`, while redo re-applies the action. Undo/redo applies to tags, importance, file renames, batch renames, folder creation, moves, copies, and trash.
  - A new action clears the redo stack. An entry that can't be reversed (the file changed elsewhere) is skipped and reported, and the rest of the batch still runs.
  - History is cleared on Quit and on the first unlock after a restart; it survives auto-lock.
- **One contract per action**: each action has one route, bodies use `media_ids` / `folder_ids` / `target_folder_id`, and responses have one key per value. Don't add alias routes for a client; fix the client.
- **Selection**: select-all is sent as the view query plus exceptions and resolved on the server, never expanded in the browser.
- **Names**: tag and group names are unique within their parent, case-insensitively, including at the top level (SQLite `UNIQUE` doesn't cover NULL parents, so `tags.py` checks). Names can't contain `/`, since tags are written by path.
- **Trash names**: entries in `.triptych/trash/` are named by time and a random id, not the file name; the original path lives only in the encrypted action log.

## Open follow-ups

- **Local trash at quit (needs a decision)**: the PRD says local trash moves to the OS trash when the app quits. The container can't reach the host's trash, so trashed files stay in each folder's `.triptych/trash/` after quit and can no longer be undone. Options: have the launcher move them to the host trash on stop and on next start, or empty them at quit with the confirmation the PRD describes.
- **Large batches**: actions run inside the request. The PRD wants big batches (thousands of files) in the background queue with progress and cancel.
- **Folder stores are written, not read**: tags and flags are mirrored into each folder's `.triptych/` store but never loaded back, so a lost catalog loses tags. Reading them back needs stable tag ids, which arrive with the Drive app-data file in milestone 3.
- **Docker image**: the completion pass couldn't build the image (Docker wasn't running); `make full` was run without the image step.
- **One unexplained test failure**: a single `pytest` run failed once and passed in the next 16 runs; the output wasn't kept. If it recurs, capture it with `pytest -rf`.
- **Milestone 3**: Drive sign-in and setup, the fake Drive, browsing with Drive thumbnails, two-way sync, the offline queue, the warmer and protected cache, and the encrypted vault for cached files.
- **Transcode caching**: MKV and AVI play through live transcode; the PRD wants a cached proxy for smooth seeking.
- **Zip archives**: browsing and extraction land in milestone 4.
