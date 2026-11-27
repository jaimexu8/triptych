# Triptych

Triptych is a private, single-user desktop media library and multi-panel composition workspace. It turns your Google Drive and local collections of images and videos into a single, unified, searchable library with zero data leakage at rest.

Everything durable is encrypted using SQLCipher and AES-GCM vault files unlocked only in memory with your passphrase. While closed or locked, nothing readable remains on disk.

---

## Current Status: Milestone 2 ("Tags and Filters")

Milestone 2 expands the foundational library viewer into a triage and organization tool:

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
  - Mark media as Important (★) directly, via tag inheritance, group rules, or parent folders.
  - Derivation reason tracking (`"Directly marked"`, `"Important via tag <name>"`, etc.).

- **Contained File Operations**:
  - All file mutations (Inline Rename, Batch Rename with patterns like `{name}_{n:03}`, Move, Trash, and New Folder) use descriptor-based directory traversal (`O_NOFOLLOW` / `fstat`) via `contained.py` to prevent symlink and traversal attacks.
  - File watcher race conditions are eliminated through atomic catalog transactions.

- **Action History & Full Undo / Redo**:
  - Every user action is recorded in a transactional action log (`action_log`).
  - Full undo (`Ctrl+Z` / `Cmd+Z`) and redo (`Ctrl+Y` / `Cmd+Shift+Z`) support across tagging, importance toggles, moves, renames, batch renames, folder creation, and trashing.

- **Filter Panel & Saved Views**:
  - Filter drawer with visual query builder for tags, importance, media type, orientation, dimensions, duration, and file size.
  - Save custom filter queries and sort orders as named Saved Views, accessible directly from the sidebar.

- **Hardened Docker Sandbox**:
  - Default filesystem mount restricted to `$HOME/Downloads` (plus fixture library in dev mode).
  - Local folder management is handled via the Settings GUI rather than open CLI mounts.
  - Removed obsolete `/private/tmp` warnings and suppressed expected empty thumbnail/reel notices.

---

## Architecture & Technology Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, SQLCipher (encrypted database), cryptography (Argon2id KDF + AES-GCM), PyAV/FFmpeg (contained descriptor probing and rendering).
- **Frontend**: React 19, TypeScript, Tailwind CSS, Vite.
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
# Start development instance (uses fixture library and dev vault)
# Passphrase for dev instance: triptych-dev
./triptych dev

# Stop development instance
./triptych stop dev

# Run fast code checks (< 2 minutes: ruff, pyright strict, eslint, tsc, pytest, vitest)
make check

# Run full validation (make check + slow media tests + vite build + docker image build)
make full

# Verify confidentiality at rest (no plaintext leakage in catalog, cache, or logs)
uv run pytest -q tests/test_at_rest.py
```

> [!NOTE]
> Never run `./triptych` without `dev` during development; `./triptych` targets your personal data directory in `~/Triptych`.
