# Nested tags and focus viewer

Plan for unifying tag groups into nested tags, focus-viewer navigation and neighbor improvements, library search/navigation fixes, and project-editor chrome.

## Goals

1. Everything is a tag. A tag may nest under another tag with unlimited depth. Groups as a separate concept go away.
2. Tag **names are globally unique** (case-insensitive). The same name cannot appear under two different parents; nesting is structure only, not a namespace.
3. Assigning a child tag shows its ancestors in the UI. Searching a parent includes descendants by default, with an exact-only escape hatch.
4. Anywhere tags are typed into a query (home search, filters, **project editor** library drawer and panel rules), both the bare name and the full ancestor path resolve to the same tag.
5. Focus-view prev/next walks only displayable media, wraps at the ends, plays local neighbor videos, and shows neighbors more often via cropping and an optional skip-to-fit toggle.
6. Sidebar view changes clear the search bar. Search stays only when the user typed (or otherwise set) a query and then opens folders via the grid, keyboard, or breadcrumbs.
7. Search results include matching and relevant directories; directories whose **name** matches the query appear first.
8. Project editor can delete the open project and rename it by clicking the title.

## Decisions (locked)

### Tags

| Topic | Decision |
| --- | --- |
| Model | Single `tag` table with nullable `parent_id` (self-FK). No `tag_group` table after migration. |
| Assignability | Any tag may be assigned to media or folders, including parents. |
| Storage on assign | Store only the assigned tag id. Do not write ancestor rows into `media_tag` / `folder_tag`. |
| Display | Show the full ancestor chain for each assigned tag (e.g. `a › b`). Deduplicate when both a parent and a child are assigned: show one chain that covers both, or two badges if the assignments are on different branches. |
| Search default | `tag:a` matches items tagged with `a` **or any descendant of `a`**, including via folder-tag inheritance (same inheritance rules as today). |
| Exact search | `tag:=a` matches only items directly tagged with `a` (still including folder inheritance for that exact tag id). Negation applies to the same expansion rules: `-tag:a` excludes the inclusive set; `-tag:=a` excludes only exact. |
| Name uniqueness | **Global**, case-insensitive. At most one tag named `Alice` in the whole vault. Nesting does not create separate namespaces. Create/rename/reparent and Drive import reject or rename collisions. |
| Paths | Path separator stays `/` (and `:` in queries, normalized to `/`). Paths are display and optional query form only (`People/Family/Alice`); the leaf name alone is enough to resolve. Names still may not contain `/`. |
| Name vs path in queries | `tag:Alice` and `tag:People/Family/Alice` resolve to the same tag when the path matches that tag’s ancestors. A path that does not match the stored ancestry fails to resolve (no silent fallback to a different tag). Partial suffixes that end at the unique leaf (`tag:Family/Alice`) also resolve if the suffix matches the trailing ancestor chain. |
| Exclusive | Boolean on a tag. When set, an item may hold at most one **direct child** of that tag. Assigning another direct child replaces the previous one. Descendants deeper than one level are not auto-cleared unless they sit under the replaced child (cascade clear only the replaced child’s assignment if present; do not walk the whole exclusive subtree). This matches today’s exclusive groups. |
| Color | Effective color: tag’s own color, else walk ancestors upward. |
| Implies favorite | Tag flag, plus inheritance: a tag implies favorite if it or any ancestor has the flag (same effective behavior as today’s group flag). |
| `group:` syntax | Keep as a deprecated alias for inclusive parent search for one release of the query language, then remove from docs. Parser accepts it; compiler resolves the name as a tag and expands descendants. |
| Wildcard | Implement `tag:People/Family/*` and `tag:Family/*` as “direct children of that tag only” (resolve the parent by name or path, then take children). |
| Short names | Always unambiguous because names are globally unique. Autocomplete may still show the full path for context, but never asks which of several same-named tags. |
| Project editor search | Library drawer filter, panel tag rules, and auto-place rules use the same search language. `tag:beach` works; `tag:Trips/beach` works for the same tag. Autocomplete in those fields suggests matches on **name and on path** (type `bea` or `Trips/` and both surface `Trips/beach`). Inserting a suggestion may insert the bare name (`tag:beach`); path form remains valid if the user types or pastes it. |
| Pinned slots, merge, Drive uids | Unchanged conceptually; pinned tags remain leaves or any tag; merge rewires assignments and deletes the source node. Merging is the supported way to collapse two concepts; create must not allow a duplicate name. |
| Counts | List APIs expose `direct_count` (assignments on this tag) and `total_count` (assignments on this tag and all descendants). UI shows total by default, with direct available in Settings. |

### Focus viewer

| Topic | Decision |
| --- | --- |
| Navigation set | Prev/next, viewer position counter, neighbor sides, and keyboard arrows use a **media-only** sequence: items with `kind === "media"` that the focus stage can display (image, display, video, stream). Skip folders. Skip zip-as-folder placeholders in this sequence (open zip still works via Enter / double-click from the grid). |
| Filmstrip | Same media-only sequence, so the strip matches what arrows step through. |
| Wrap | Circular: from last media to first, and first to last. Always on in focus view; no setting. |
| Grid / list selection | Unchanged: folders remain selectable and openable from the home grid/list. Only the focus-view stepping filter changes. |
| Neighbor crop | Main media never crops (`object-fit: contain`). Neighbors may crop up to **20%** of the overflow axis (`object-fit: cover`, centered) when they would otherwise fail the fit check. |
| Skip-to-fit toggle | New setting `focus_neighbor_skip_fit` (default **off**), exposed on the viewer bar next to Prev/Next and togglable when neighbors are on. When on: if the immediate media neighbor still cannot fit even with the 20% crop budget, walk further in that direction (wrapping) until a media item fits or the walk returns to the current item. When off: hide that side if it does not fit. |
| Neighbor video, local | If the neighbor file is already on disk (local source, or Drive blob present / synced / cached enough to play from `/file` without waiting on a full download), render `<video>` in the neighbor slot and autoplay (respect `video_muted` and `video_loop`). |
| Neighbor video, not local | Show poster/thumbnail (first frame stand-in). Start playback when that item becomes current, or immediately if the user clicks the neighbor preview. |
| Preload | Keep image blob preload. For videos in the media sequence, warm the next local video more aggressively when neighbors are enabled; non-local videos stay poster-only until focused or clicked. |

### Library search and navigation

| Topic | Decision |
| --- | --- |
| Sidebar clears search | Every sidebar **view** click (Drive, All files, Local, Recent, Favorites, Projects, Archive, Duplicates, Settings, source roots) clears `search`, then navigates. Today only `navigate` runs, so a prior tag query stays in the bar. |
| Tag / saved view | Sidebar tag and saved-view clicks still set a new search string (they replace the query). No separate clear step needed. |
| Keep search on folder drill | Opening folders via grid, Enter, keyboard, or breadcrumbs does **not** clear search. That is the path that keeps an active query while changing folders (including after a sidebar tag filter). No `searchOrigin` flag. |
| Folders in search | When `search` is non-empty, include folders that **match the query themselves** (name / path / folder tags as applicable) or are **relevant containers** (subtree has matching media, or the folder is tagged in a way that satisfies the query). A directory shows up if it matches or sits under the same search. |
| Search ranking | When searching: (1) folders whose **name** matches the query, first; (2) other relevant folders; (3) matching media. Keep existing media sort within the media tier. |
| Folder view + search | In non-flat `folder` view with search, filter child folders to relevant ones (stop listing every sibling unfiltered). |
| Gap today | `_folder_where` returns no folders for `view=all` with search (and drops folders for `important` + search). Plain text hits only `media_fts`. PRD already says plain words match file and folder names. |

### Project editor chrome

| Topic | Decision |
| --- | --- |
| Delete project | Add a Delete project control in the editor chrome with a confirm modal. Same API as the Projects list (`DELETE /api/projects/{id}`), then navigate back to Projects and toast. Today delete exists only on `ProjectsPage`; the editor has no project-delete control. |
| Rename on title | Clicking the project name in the editor opens rename (inline edit or small modal mirroring ProjectsPage). `PATCH` the name; sync local `project` state and `openProject` in `Home` so the hotbar title updates. |
| Settings name | Keep the name field in project Settings; both paths share the same PATCH. |

---

## Tag data model

### Schema (after migration)

```sql
CREATE TABLE tag (
    id INTEGER PRIMARY KEY,
    parent_id INTEGER REFERENCES tag (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT,
    exclusive INTEGER NOT NULL DEFAULT 0,
    implies_important INTEGER NOT NULL DEFAULT 0,
    pinned_slot INTEGER UNIQUE CHECK (pinned_slot BETWEEN 1 AND 9),
    position INTEGER NOT NULL DEFAULT 0,
    uid TEXT,
    published INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX tag_name_ci ON tag (lower(name));
```

Sibling `UNIQUE (parent_id, name)` is replaced by the global case-insensitive unique index. `media_tag` and `folder_tag` stay as they are (FK to `tag.id`).

### Migration steps

1. Add nullable `parent_id`, `exclusive`, `position` to `tag` if missing; ensure `uid` / `published` already present.
2. For each `tag_group` row, insert a `tag` row with the same `name`, `color`, `exclusive`, `implies_important`, `position`, and a stable `uid` (reuse group `uid` from `0006` so Drive definitions stay aligned).
3. Map old `tag_group.id` → new tag id; set each converted node’s `parent_id` from the mapped parent group.
4. Point existing leaf tags’ `parent_id` at the mapped former `group_id`; clear `group_id`.
5. **Resolve name collisions** (same `lower(name)` across former groups, or between a converted group and a leaf): keep the row with more total assignments (media + folder), tie-break lower id; rename losers to `{ImmediateParentName} {name}`, then `{Grandparent} {Parent} {name}` if still colliding, until unique. Record renames in the migration log / action note so they are discoverable.
6. Create `tag_name_ci` unique index on `lower(name)`.
7. Drop `tag.group_id` and the `tag_group` table (and related indexes).
8. Paths stay computed in API responses (not stored).

Drive `triptych-tags.json`: bump format, export a single `tags` array with `parent_uid` instead of separate `groups` / `tags`. Importer accepts both formats during transition; exporter writes only the new format.

Folder sidecar `tags.db` already stores tag uids only; no structural change beyond ensuring definitions sync still upserts the tree.

### Server API

- Replace `/api/tag-groups*` with tag tree operations on `/api/tags`:
  - `GET /api/tags` — flat list with `parent_id`, `path`, `direct_count`, `total_count`, flags.
  - `GET /api/tags/tree` — nested tree (already stubbed; become the primary Settings shape).
  - `POST /api/tags` — create with optional `parent_id`.
  - `PATCH /api/tags/{id}` — rename, reparent, color, exclusive, implies_important, pin.
  - `DELETE /api/tags/{id}` — query `mode=delete_children|reparent_children` (default reparent to parent).
  - Keep bulk assign / state / pinned endpoints; drop group-specific routes after web migrates.
- `get_tag_path` walks `parent_id` instead of group chain.
- Exclusive enforcement in `assign_tags` / `assign_folder_tags`: if the new tag’s parent is exclusive, remove other direct children of that parent on the same items.
- Importance: `implies_important` effective if self or any ancestor is set.
- Search compiler:
  - Resolve a tag ref by bare name (global) or by path / trailing path suffix; then apply expansion.
  - Inclusive expansion: resolved tag → that id plus all descendants.
  - `tag:=` → no descendant expansion.
  - `tag:…/*` → direct children only.
  - `group:` → same as inclusive resolve-by-name for transition.
- Create/rename/import: enforce global unique `lower(name)`; return a clear 409-style error if the client tries to collide.

### Web UI

- **Settings › Tags**: one tree of tags; create child under selection; drag-and-drop reparent with cycle prevention; exclusive and implies-favorite on any node; merge unchanged; create/rename validate global uniqueness before save.
- **Tag picker (T)**: collapsible tree + search by name or path; creating a tag can pick a parent; reject duplicate names.
- **Info panel / hotbar**: badges show ancestor chain; exclusive sibling sets still render as a chip row under the exclusive parent’s name.
- **Filter panel**: add exact-match option; emit `tag:=` when selected. Sidebar click may emit inclusive `tag:"Name"` (bare name is enough); path form still accepted.
- **Project editor** (`LibraryDrawer`, `PanelRuleModal`, `AutoPlaceModal`):
  - Same query language as home search; bare `tag:Name` and path `tag:Parent/Name` both work.
  - Shared tag-query autocomplete (name and path substring match) so authors are not forced to type the full group path. Choosing a suggestion inserts the bare-name form by default.
  - Placeholder / help text mention both forms (e.g. `tag:beach` or `tag:Trips/beach`).
- **Types**: collapse `Tag` / `TagGroup` into one `Tag` with `parent_id` and optional `children` on tree responses.

### Tests

- Migration: group tree → tag tree preserves paths, assignments, uids, exclusive, pins; colliding names renamed deterministically; `tag_name_ci` holds.
- Search: bare name, full path, trailing suffix, inclusive, exact, wildcard, negation, folder inheritance, deprecated `group:`.
- Uniqueness: create/rename/import reject duplicates case-insensitively.
- Exclusive: sibling replacement; assigning a parent itself does not clear children unless that parent is a direct child of another exclusive parent.
- Drive import/export round-trip on new JSON shape and legacy shape.
- Project editor: library drawer and panel rules resolve `tag:Name` without a path; path form still works; autocomplete matches name and path.
- UI unit tests for path rendering and picker filtering.

### Out of scope for this change (follow-ups)

- Co-occurrence suggestions.
- Tag aliases.
- Bulk reparent of many tags in one dialog beyond drag-and-drop.

---

## Focus viewer

### Media sequence

Add a small helper (e.g. `mediaSequence.ts`) used by `Home.tsx` focus stepping, `FocusView` neighbors, `Filmstrip`, and the viewer counter:

- Input: `PagedList` + current list index (or media id).
- Output: ordered list of focusable media indices (or a cursor with `prev` / `next` that wraps).
- `stepFocus(dir)` moves on that sequence with modulo wrap.
- Opening focus from a folder: Enter opens the folder sheet as today; arrows from a folder sheet do not apply this sequence until a media item is focused. Opening focus from a media item uses the sequence.

Position label: `N of M` where `M` is the media-only count and `N` is 1-based index in that sequence.

### Neighbor layout (`neighborLayout.ts`)

1. Fit main with `fitContain` (unchanged; never upscale; never crop).
2. For each side, compute ideal neighbor box at main’s displayed height.
3. If `idealWidth + gap <= room`, show contained.
4. Else if cropping at most 20% makes width fit (`croppedWidth = room - gap`, and `croppedWidth / idealWidth >= 0.8`), show with cover crop.
5. Else no fit for that candidate.
6. If `focus_neighbor_skip_fit` and step 5 failed, try the next media in that direction (wrap, skip current), repeat until fit or exhausted.

Main size never shrinks to make room for neighbors.

### Neighbor media component

- Images: existing preload blob / file URL; `object-fit` contain or cover per layout result.
- Videos (local): `<video autoPlay playsInline muted={settings} loop={settings}>` sized like neighbors; click focuses that item (same as today).
- Videos (not local): `<img>` poster/thumb; click focuses **and** begins playback once current; optional click-without-navigate is unnecessary—click selects that neighbor as current, which starts play.

Local detection: reuse existing media status / cache signals already available to the client (`MediaInfo` / item fields that indicate file or blob readiness). If ambiguous, treat as not local (poster path).

### Settings and chrome

- `focus_neighbors` — existing.
- `focus_neighbor_skip_fit` — new boolean, default false; ViewerBar control visible when neighbors enabled; persist like other viewer settings.
- Hotkey: none new required; optional follow-up to bind skip-fit. `N` remains neighbors on/off.

### Tests

- `mediaSequence`: skips folders, wraps, stable order.
- `neighborLayout`: contain, 20% crop boundary, reject beyond crop, skip-to-fit walks.
- Component/e2e: arrows skip folders; last→first; local video neighbor autoplays; non-local shows poster until focused; main never cover-cropped.

---

## Library search and navigation

### Sidebar clears search

Bug today: tag (or saved-view) click sets `search` in `Home.tsx` (`setSearch(\`tag:"${tag.path}"\`)` + navigate to All files). Other sidebar entries only call `navigate` via `Chrome.tsx` and leave `search` set.

- Add `navigateFromSidebar(next)` in `Home` that `setSearch("")` then `navigate(next)`.
- Wire `Sidebar` `onNavigate` to it; leave `navigate` alone for `openIndex`, breadcrumbs, parent nav, and flat toggle.
- Tag and saved-view handlers still set search + navigate (they replace the string).

### Folders in search results

- Extend browse `_folder_where` / folder search so a non-empty `search` returns folders that match the query (name / path / folder tags) or contain matching descendant media.
- Split or dual-compile as needed so folder-safe terms work; media-only terms can still match a folder via `EXISTS` on subtree media.
- When searching, order: name-matched folders → other relevant folders → media (existing media sort within that tier).
- In non-flat `folder` view with search, filter children instead of listing every sibling.
- Align plain-word search with the PRD: file and folder names.

### Tests

- E2E: type or tag-filter → open a subfolder → search remains; click All files in sidebar → search empty.
- Browse/API: name-matched folder in `view=all`; folder with only matching descendants; name-matched folder before media; `important` + search keeps matching folders; `folder` + search filters siblings.

---

## Project editor chrome

### Delete

- Add Delete project to `EditorHeader` / `ProjectEditor` with confirm modal (same copy pattern as `ProjectsPage`).
- On confirm: `DELETE /api/projects/{id}`, navigate to Projects, toast; clear `openProject` in `Home` if needed.

### Rename on title

- Make `editor-title` open rename (inline or modal mirroring `ProjectsPage.applyRename`).
- `PATCH` name; update editor `project` state and `openProject` in `Home` for the hotbar.
- Keep Settings name field on the same PATCH path.

### Tests

- E2E or component: rename from editor title updates header and persists; delete from editor confirms, removes project, returns to Projects list.

---

## Implementation order

1. **Viewer media sequence + wrap** — `mediaSequence`, wire `Home` / filmstrip / counter; tests.
2. **Neighbor layout crop + skip-fit setting** — `neighborLayout` + ViewerBar + CSS `object-fit`; tests.
3. **Neighbor video play-when-local** — `NeighborMedia` + preload warm path; tests.
4. **Tag schema migration + server tag tree API** — SQL migration, `tags.py`, routes, search compiler, Drive definitions; tests.
5. **Web tag UI** — types, Settings tree, picker, info panel, filter exact, global-name validation; remove group client routes.
6. **Project editor tag entry** — shared autocomplete for library drawer + panel/auto-place rules; bare name and path both documented and tested.
7. **Sidebar search clear** — `navigateFromSidebar` in `Home`; wire Sidebar `onNavigate`; e2e for clear vs keep.
8. **Folders in search + name-first ranking** — browse folder search branch, ranking, folder-view filter; browse/API tests. Can ship with or after step 4 search-compiler work.
9. **Project editor delete + title rename** — `EditorHeader` / `ProjectEditor`; independent of tags/viewer.
10. **PRD / README** — update tag-group language to nested tags; document global unique names, `tag:=`, `/*`, bare vs path query forms; document viewer behavior; document sidebar search clear and folders-in-search ranking.

Ship 1–3 behind no flag (behavior changes are local and additive). Ship 4–6 together so the client never talks to removed group endpoints. Steps 7–9 are independent of each other and can ship as soon as ready.

## Done when

- No `tag_group` in catalog; Settings edits a single nestable tag tree.
- Tag names are globally unique case-insensitively; create/rename cannot collide.
- `tag:Name` and `tag:Parent/Name` resolve the same tag; `tag:parent` returns child-tagged items; `tag:=parent` does not unless the parent was assigned directly.
- Project editor library filter and panel rules accept bare tag names and path forms, with autocomplete on both.
- Focus arrows never land on directories; first↔last wrap works.
- Neighbors appear in more layouts via crop; skip-fit toggle works; main media stays uncropped.
- Local neighbor videos autoplay; remote neighbors show a still until focused or clicked through.
- Sidebar view clicks clear the search bar; opening folders from search results keeps the query.
- Search results include matching and relevant directories; name-matched directories appear before other folders and media.
- Project editor can delete the open project (with confirm) and rename it by clicking the title.
- Migration and search tests green; viewer unit and e2e coverage for the new behaviors.
