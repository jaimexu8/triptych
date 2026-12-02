# Triptych

Triptych is a private, single-user desktop media library and multi-panel composition workspace. It turns your Google Drive and local collections of images and videos into a single, unified, searchable library with zero data leakage at rest.

Everything durable is encrypted using SQLCipher and AES-GCM vault files unlocked only in memory with your passphrase. While closed or locked, nothing readable remains on disk.

---

## Current Status: Milestones 1–7 complete, plus post-milestone features

Library, tags/filters, Google Drive (production OAuth + Drive v3 client, plus `FakeDrive` in dev/tests), local `.triptych/` tag read-back, cached video transcode proxies, background batch action jobs, local trash handoff on quit, zip archives, duplicates, projects, auto-placement, and image/PDF/video export are all implemented and verified with `make check`, slow media tests, and Playwright e2e.

Added since Milestone 7:

- **Archive**: Archive files or folders from anywhere (`Shift+A`, the hotbar, or the right-click menu) into a top-level `Archive` folder in Google Drive. Drive items are moved; local items are uploaded with a streaming resumable upload, then the originals go to Triptych's trash. Both are undoable. Archived items drop out of All files, Recent, Important, search, Duplicates, auto-placement, and background warming. Inside the Archive (sidebar, between Projects and Duplicates), previews load only when you select, hover-preview, or open a file, unless the whole Drive is kept offline.
- **Zip browsing**: Double-click a zip to browse it as a read-only virtual folder. A zip whose only top-level entry is a folder opens straight into that folder. View or extract single entries, or select several zips and extract them all at once.
- **Browser history navigation**: Folder and view changes are pushed to browser history, so trackpad swipes and back/forward buttons move through the library.
- **Auto-unlock**: The vault unlocks as soon as the correct passphrase is typed, without pressing Enter.

Milestone 2 turned the library viewer into a triage and organization tool:

- **Search Language & Query Parser**:
  - Expressive query grammar with support for boolean combinators (`AND`, `OR`, `NOT`, `-`), grouping parentheses, and field filters.
  - Supported filters: `tag:<name>`, `group:<name>`, `type:image|video|zip|other`, `ext:<ext>`, `is:important`, `is:untagged`, `width:>1000`, `height:<800`, `duration:>30s`, `size:>10MB`, and full-text name matching.
  - Backed by an AST parser and indexed SQL query compiler with table-driven test suites.

- **Tag Management & Exclusive Groups**:
  - Hierarchical tag groups with arbitrary nesting (`parent_id`).
  - Exclusive groups enforcing mutual exclusivity (assigning a tag in an exclusive group automatically replaces other tags from the same group).
  - Pinned slots 1–9 for quick tagging from the hotbar.
  - Custom tag colors and tag rules (tags can imply item importance).

- **Importance Marks**:
  - Mark files or folders as Important (★) directly, through a tag or group rule, a parent folder (covering subfolders and files added later), or a saved view.
  - Derivation reason tracking (`"Directly marked"`, `"Important via tag <name>"`, etc.).

- **Contained File Operations**:
  - All file mutations (Inline Rename, Batch Rename with patterns like `{name}_{n:03}`, Move, Copy, Trash, and New Folder) use descriptor-based directory traversal (`O_NOFOLLOW` / `fstat`) via `contained.py` to prevent symlink and traversal attacks.
  - File watcher race conditions are eliminated through atomic catalog transactions.

- **Action History & Full Undo / Redo**:
  - Every user action is recorded in a transactional action log (`action_log`).
  - Full undo (`Ctrl+Z` / `Cmd+Z`) and redo (`Ctrl+Y` / `Cmd+Shift+Z`) support across tagging, importance toggles, moves, copies, renames, batch renames, folder creation, and trashing. A file changed elsewhere is skipped with the reason shown.
  - History lasts until you quit (it survives auto-lock) and is listed in the History panel.

- **Explorer Actions**:
  - Cut, copy and paste (`Ctrl/Cmd+X`, `C`, `V`), drag and drop onto folders in the grid, breadcrumb or sidebar (hold Alt to copy), and a right-click menu.
  - Select all works on the whole view, including items not yet loaded. Trashing 10 or more items asks once.
  - Every hotkey can be changed in Settings › Hotkeys; press `?` for the cheat sheet.

- **Filter Panel & Saved Views**:
  - Filter drawer with visual query builder for tags, importance, media type, orientation, dimensions, duration, and file size.
  - Save custom filter queries and sort orders as named Saved Views, accessible directly from the sidebar.

- **Hardened Docker Sandbox**:
  - Default filesystem mount restricted to `$HOME/Downloads` (plus fixture library in dev mode).
  - Local folder management is handled via the Settings GUI rather than open CLI mounts.

---

## Architecture & Technology Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, SQLCipher (encrypted database), cryptography (Argon2id KDF + AES-GCM), PyAV/FFmpeg (contained descriptor probing and rendering).
- **Frontend**: React 19, TypeScript, plain CSS, Vite. Browser tests use Playwright.
- **Runtime**: Docker Compose containerization running with unprivileged user permissions and narrowed directory mounts.

---

## Getting Started

### Prerequisites

- macOS or Linux (WSL2)
- Docker Desktop (or Docker Engine with Compose)
- Python 3.12+ (with `uv`)
- Node.js 20+

### Development Commands

```bash
# Start development instance (uses fixture library, FakeDrive, and dev vault)
# Passphrase for dev instance: triptych-dev
./triptych dev

# Start development instance against real Google Drive OAuth
./triptych dev --drive

# Stop development instance
./triptych stop dev

# Run fast code checks (< 2 minutes: ruff, pyright strict, eslint, tsc, pytest, vitest)
make check

# Run full validation (make check + vite build + browser tests + slow media tests + docker image build)
make full

# Run only the browser tests (Playwright drives your installed Google Chrome)
make e2e

# Verify confidentiality at rest (no plaintext leakage in catalog, cache, or logs)
uv run pytest -q tests/test_at_rest.py
```

> [!NOTE]
> Never run `./triptych` without `dev` during development; `./triptych` targets your personal data directory in `~/Triptych`.
