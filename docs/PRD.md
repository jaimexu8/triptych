# Triptych PRD

Last updated 2026-12-08.

## Overview

Triptych is a local app that turns your Google Drive and local folders of images and videos into one tagged, searchable library, and lets you build multi-panel compositions from it: three photos side by side, a photo-video-photo strip, a 2x2 grid. It runs a server on your machine and opens in the browser. Media comes from local folders or from Google Drive, and nothing is sent anywhere except your own Drive.

**Problem.** File browsers show one file at a time and have no tags. Slideshow and editing tools can put media side by side, but they make you hunt for files by hand and know nothing about how you've organized them.

**Goals**

- Browse, tag, sort and filter tens of thousands of files without lag, with one-keypress triage: tag, trash, rename or move.
- Build multi-panel slides by hand, or fill them automatically from tag rules.
- Play projects in the browser, and export them as MP4, PDF or a single image.
- Work from Google Drive without downloading it: browse and search all of it, optionally sync folders locally from Settings, and keep tags and projects on Drive so every computer sees them.
- Find anything with a search language, and find and clean up exact duplicates.
- Leave nothing readable on disk while Triptych is closed or locked.

**Non-goals (v1)**

- Editing media contents (cropping files on disk, color correction, trimming source files). File operations are limited to rename, move, copy, new folder, upload, extract and trash.
- Sharing or collaboration with other users, and cloud services other than Google Drive.
- A timeline video editor with transitions, titles or audio mixing.
- Mobile apps.
- Music, soundtracks or any audio added to projects. Not planned.
- Shared drives and Shared with me. Triptych covers My Drive only. Not planned.
- Themes, light mode or color customization. Not planned.

**Glossary**

| Term | Meaning |
| --- | --- |
| Source | Where media comes from: Google Drive (My Drive only) or a local folder. |
| Catalog | The encrypted local database (`~/Triptych/catalog.db`) of file details, tags and settings for every source. Always rebuildable. |
| Vault | Triptych's encryption of everything it stores on disk, unlocked by your passphrase. |
| Blob store | The folder of encrypted files holding synced and cached Drive files. Its location is set in Settings. |
| Cloud only, Cached, Synced | A Drive file's local state: nothing on disk; on disk until evicted; kept on disk and in sync (chosen in Settings). "Pinned" in the data model means Synced. |
| Important (Favorite) | Media marked ★, directly or through a folder, tag or saved view. The UI calls these Favorites; the code and this spec say important. |
| Warmer | The background worker that prepares thumbnails, reels and previews for Important media. |
| Reel | The short clip montage a video plays on hover. |
| Home view | The file explorer Triptych opens to after unlock. |
| Focus view | One item shown large, with the hotbar and info panel. Earlier text may call it the viewer. |
| Hotbar | The action bar along the bottom of every view. |
| Project, slide, layout, panel | A project is a list of slides; each slide uses a layout of panels; each panel holds one image or video. |
| Open project | The most recently edited project, named on the hotbar. P adds to it. |

## Users and use cases

The primary user is one person on their own computer, with a large personal media archive: a photographer, a hobbyist videographer, or someone sorting family media. They want to organize first and present second. Triptych has exactly one user, connecting a personal Gmail account; multi-user support is out of scope.

| Use case | What the user does |
| --- | --- |
| Triage a new folder | Opens a directory and steps through files, tagging, trashing, renaming or moving each with one key. |
| Find a subset | Searches tag:beach -tag:blurry is:portrait, or type:video duration<30s. |
| Find unfinished work | Filters to untagged media to see what still needs tagging. |
| Hand-build a slide | Picks a 3-up layout and drags two photos and a video into the panels. |
| Auto-build a slideshow | Gives each panel a tag rule and lets Triptych generate slides until it runs out of matches. |
| Share the result | Plays it fullscreen, or exports an MP4, a PDF (one page per slide), or a single PNG/JPEG. |
| Work from Google Drive | Browses and tags the whole Drive without downloading it, from either computer, and sees the same tags on both. |
| Clean up | Opens Duplicates, keeps the oldest copy of each file, and trashes the rest in one undoable step. |

## Visual design

Triptych has one dark theme: background #0E0B19 and highlight #DF3C85. There are no other themes and no color settings.

| Role | Color | Used for |
| --- | --- | --- |
| Background | #0E0B19 | App background, unlock screen, behind media |
| Surface | #171326 | Sidebar, top bar, hotbar, status bar, info panel |
| Raised | #211B33 | Menus, popovers, hover previews, dialogs, hovered tiles |
| Border | #2E2745 | Dividers, tile outlines, input outlines |
| Text | #ECEAF4 | Primary text (16.3:1 on the background) |
| Secondary text | #A7A1BC | Labels and file details (7.8:1) |
| Muted text | #7D7795 | Placeholders, disabled items (4.6:1) |
| Highlight | #DF3C85 | Selection outline and 20% fill, keyboard focus ring, active sidebar item, toggled tag chips, Important star, search chips, progress bars, links, primary buttons (4.7:1 as text) |
| Text on highlight | #0E0B19 | Labels on filled highlight buttons; white on #DF3C85 is only 4.1:1 |
| Danger | #FF6B5E | "Delete forever", errors; kept clearly apart from the highlight |
| Success, warning | #3FCF8E, #F2B84B | Sync finished; offline or sync paused |

- The highlight marks state and the primary action only, never decoration, so a selected tile or focused control is always the pinkest thing on screen.
- Media is never tinted or framed in color; thumbnails sit directly on the background.
- Keyboard focus is always visible as a highlight ring, since much of Triptych is driven from the keyboard.
- The page declares a dark color scheme, so scrollbars and built-in browser controls match.
- Colors are defined once as CSS variables; no component sets its own colors.

**Unlock screen**

- The whole window is the background color. There is no logo, title, label, button, hint or link.
- The only thing on screen is a blinking cursor in the center, in the highlight color. Each typed character adds an asterisk to the left of the cursor; Backspace removes one; Enter submits.
- A wrong passphrase clears the asterisks and the cursor shakes briefly; no message appears. After 5 wrong attempts, each further attempt waits a few seconds longer.
- The correct passphrase opens the home view, or the view that was open before auto-lock.
- If the correct passphrase takes more than half a second to open, a status line under the cursor says what is happening: "Unlocking…", or that the library is being updated for a new version.
- The browser tab has an empty title and no icon, so the tab reveals nothing either.
- Pasting works, so a password manager's copied passphrase can be used. The input has a label for screen readers only.
- Creating the passphrase on first run is a separate, one-time screen and the only pre-unlock screen with text (see First run and updates).

## Library

Each source is a local folder (with its subfolders) or Google Drive. The All files view combines every source in one grid that stays responsive at 50,000+ files.

**Home view**

After the passphrase, Triptych opens to a file explorer like Google Drive's: the root of My Drive, shown as folders and files, with the sidebar on the left, the search bar on top and the hotbar at the bottom.

```
+------------------------------------------------------------------------------+
| My Drive > Trips    [ Search: tag:rating:1 tag != h ]        Grid/List  Sort |
+-----------------+------------------------------------------------------------+
| My Drive        |  [2023/]   [2024/]   [Paris/]                              |
| All files       |                                                            |
| Local folders   |  [beach.jpg] [*sunset.mp4*] [2019.zip] [img_04.heic]       |
| Important       |  [         ] [            ] [        ] [           ]       |
| Recent          |                                                            |
| Saved views     |                                                            |
| Tags            |                                                            |
| Projects        |                                                            |
| Duplicates      |                                                            |
| Drive trash     |                                                            |
| Settings        |                                                            |
| (\ hides)       |                                                            |
+-----------------+------------------------------------------------------------+
| (1 Beach) (2 Family) (3 Keep) (Tags T)   Star Trash Rename Move Extract Undo |
+------------------------------------------------------------------------------+
| 1 of 214 selected, 48 MB                                  Syncing, 3 waiting |
+------------------------------------------------------------------------------+
```

- **Top bar:** search bar (focus with / or Ctrl/Cmd+F), breadcrumb path, grid or list toggle, sort menu, sync status.
- **Sidebar** (toggle with \\ or its button): My Drive (home), All files (flat), Local folders, Important, Recent, Saved views, Tags (the group tree), Projects, Duplicates, Drive trash, Settings. Dragging files onto a folder or tag in the sidebar moves or tags them.
- **Main area:** folders first, then files, in grid view (thumbnails) or list view (columns: name, type, size, dimensions, duration, modified, tags; columns can be resized, reordered and hidden). Double-click or Enter opens a folder or a file in focus view.
- **Hotbar** (toggle with H or its button) along the bottom; hidden, its hotkeys still work.
- **Status bar:** item count in the view, selection count and total size, background work in progress.
- Navigation history: Alt+← / Alt+→ (Cmd+\[ / Cmd+\] on Mac) go back and forward; Backspace in an empty selection goes up a folder on Windows-style keymaps. Sidebar and hotbar visibility are remembered.
- **Recent** lists files opened or changed in Triptych, newest first. **Drive trash** lists items in Drive's trash with Restore; "Delete forever" asks for typed confirmation.

**Local folder sources**

- Add or remove local folders in Settings › Local folders. Each folder is mounted into the Docker container, so adding or removing one restarts the container (about 5 s) and asks for the passphrase again.
- On first open, Triptych creates `<path>/.triptych/` to hold that folder's tags and indexes the folder in the background. Thumbnails and reels go to the central encrypted cache in `~/Triptych`, never into the folder. The grid shows files as soon as they are found.
- A file watcher picks up added, renamed and deleted files while the app is running. A rescan on open catches changes made while it was closed.
- Moved or renamed files keep their tags. Files are matched by a content hash when the path changes.
- **Read-only folders** (camera cards, network shares) keep their tags in \~/Triptych instead of inside the folder.
- **With the vault on,** a folder's .triptych/ database is encrypted with your passphrase and its own salt stored beside it, so it still travels with the folder and opens on any computer where you use that passphrase. The local media files themselves stay as they are.

**Supported formats (v1)**

- Images: JPEG, PNG, WebP, GIF, HEIC, AVIF.
- Videos: MP4, MOV, WebM, MKV, AVI. Formats the browser can't play are transcoded to a cached proxy on first view.

**Grid**

- Virtualized: only visible thumbnails are in the DOM. Adjustable thumbnail size.
- Thumbnails are generated in the background and cached in `~/Triptych/thumbs/`, encrypted. Videos get a poster frame and a duration badge.
- Selection and mass actions work like a file explorer; see Selection and undo.
- Group by subfolder, or show everything as one flat list.

**Hover previews**

Resting the mouse on a tile for 400 ms shows what's inside without opening it. Moving the mouse away closes the preview.

- **Folders** get the same popover as zips: a 3×3 grid of thumbnails sampled evenly across the folder and its subfolders, "+N more", counts of images, videos, zips and other files, and total size. It comes straight from the catalog and the thumbnail cache, so it costs no requests beyond any thumbnails not yet cached.
- **Zips**: see Archives.
- **Videos** play a preview reel in the tile: short, muted clips taken from evenly spaced points across the whole video, played back to back on a loop. A thin bar under the tile marks which part of the video each clip comes from.
  - Clips are 1.5 s each. The number scales with length: 4 clips up to 2 minutes, then one more per 30 s, up to 10 (from about the 5% to the 95% point). Videos under 10 s just play, muted.
  - Moving the mouse left and right across the tile jumps to the clip for that part of the video.
  - Reels are small (low resolution, a few hundred KB) and stored in the thumbnail cache, encrypted on vault machines.

**How video reels are made**

- ffmpeg seeks to each point and cuts a low-resolution clip. For a cloud-only video it reads through the local server, which fetches only the video's index and the few MB around each point with range requests, never the whole file.
- Clips are made one at a time, and the reel starts playing as soon as the first clip is ready; until then the tile shows Drive's thumbnail with a small spinner. The first hover over an uncached video takes a few seconds; after that, it's instant.
- **Cost:** making a reel for a cloud video downloads roughly 2–10 MB per clip, depending on bitrate. That's fine on hover, but too much to do for tens of thousands of videos up front, so by default reels for cloud videos are made only on hover, except for media marked Important (see Tag groups and importance). Reels for pinned and local videos are made in the background, since that reads only the local disk.
- **Settings:** hover previews on or off, clip length and maximum count, and "pre-make reels for tiles on screen" (off by default) for fast connections.
- Videos inside zips get a reel after extraction.

**Focus view**

- Clicking an item or pressing Enter opens it in focus view: shown large, with the hotbar underneath and a side panel with file info (name, path, type, dimensions, duration, size, date) and tags. Esc returns to the grid at the same position.
- Items in a folder are media, subfolders and zips, in the current sort and filter order.
- **Left / Right** step to the previous / next item in the current folder.
- **Down** goes into the selected subfolder or zip, opening its first item. **Up** goes back out to the containing folder, with the folder or zip you came from selected.
- In the flat All files view there are no levels, so Up / Down jump to the first item of the previous / next folder.
- **A selected folder or zip** shows a full-size preview: a contact sheet of its contents filling the view, scrollable, with counts of images, videos and other files and the total size. For a zip, the hotbar shows Extract and Trash.
- Inside a zip, items open in focus view as usual but are read-only: tag, rename and move are disabled, and the hotbar offers "Extract this item" and "Extract all".
- Videos play with controls; loop and mute are toggles. The next and previous items are prefetched.

```mermaid
flowchart LR
  subgraph Trips["Trips/"]
    A[beach.jpg] <--> B[sunset.mp4] <--> C[2019.zip] <--> D[Paris/]
  end
  subgraph Zip["Inside 2019.zip"]
    E[img_001.jpg] <--> F[img_002.jpg]
  end
  C -- "Down: enter" --> E
  E -- "Up: back out" --> C
```

With 2019.zip selected, Down opens img\_001.jpg; Up from any item inside returns to 2019.zip in Trips/.

**All files view**

The All files view, in the sidebar, is one grid of every image and video Triptych can reach, from every local folder you've added and from your whole Drive, downloaded or not.

- Reached from the sidebar, where each source (local folders, and My Drive with its folder tree) is also listed.
- Sort, search, tagging and the hotbar work the same as in a folder. Each tile has a badge for where it lives: local, cloud only, cached or synced.
- A synced Drive file appears once, not as a separate local copy.

How it stays fast with tens of thousands of files that aren't on disk:

1. **Index the metadata, not the files.** On connect, Triptych lists every image and video in Drive through the API, 1,000 files per request. It stores name, folder, type, size, dimensions, duration, dates, checksum and tags in a local catalog. 50,000 files take about 50 requests. After that, Drive's changes feed sends only what changed.
2. **The grid reads the local catalog.** Sorting, filtering and scrolling never wait on the network, so a cloud-only library feels the same as a local one.
3. **Thumbnails load on demand.** Only tiles on screen, plus one screen ahead, fetch their thumbnail from Drive. Thumbnails are cached on disk with a size cap (default 2 GB) and evicted oldest-first. A folder you've never scrolled through shows placeholders for a moment.
4. **Full files load when opened.** Images download to the cache. Videos stream through the local server with range requests, so playback starts without downloading the whole file.
5. **Offline.** The whole catalog stays browsable, sortable and taggable using cached thumbnails. Tag changes queue until you reconnect.

The catalog lives at `~/Triptych/catalog.db` and combines every source. Tags are still stored with each source (in `.triptych/` for local folders, on Drive for Drive files), so the catalog can always be rebuilt.

## Tagging

Tags are user-created labels, applied in focus view or in bulk from any view. Drive files keep their tags on Drive; local files keep them in their folder's `.triptych/`, or in `~/Triptych` for read-only folders.

- **Tag management.** Create, rename, recolor, merge and delete tags. Deleting a tag asks for confirmation and shows how many files use it.
- **Tag the current file.** Focus view's tag panel shows tags as toggle chips under their groups, with type-to-search and Enter to create a new tag.
- **Shortcuts.** Number keys 1–9 toggle the nine favorite tags on the hotbar (see Quick actions and hotbar).
- **Bulk tagging.** With several files selected, add or remove a tag on all of them. Chips show whether a tag is on all, some or none of the selection.
- **Undo.** Every tag change can be undone; see Selection and undo.
- Tags belong to nested groups, some of them exclusive; see Tag groups and importance.

## Tag groups and importance

Tags live in nested groups, and any file or folder can be marked Important. Importance decides where Triptych spends bandwidth ahead of time: important media get thumbnails, video reels and previews prepared in the background and ready at launch; everything else is prepared only when you look at it.

**Tag groups**

- A group holds tags and subgroups, e.g. People › Family › Alice. Tags are written by path (`People/Family/Alice`), so names need to be unique only within their group.
- **Exclusive groups** allow one tag per file: picking one replaces the other. Examples: Status (To sort, Keep, Reject), Rating (1–5). Other groups allow any number.
- Tags inherit their group's color unless they set their own.
- The all-tags dropdown (T) lists tags under collapsible group headers and searches across all groups. Favorites (1–9) can come from any group.
- Rules understand groups: `group:People` matches any tag in People or its subgroups; `People/Family/*` matches its direct tags.
- Deleting a group asks whether to delete its tags or move them up to the parent group.
- Group and tag definitions live in Triptych's app-data file on Drive. Files store only tag IDs, so renaming a tag or moving it to another group changes no files.

**Importance**

- Two levels: Normal (default) and Important (★). Hotkey F and a star on the hotbar toggle it, for one file or a selection.
- Importance can come from four sources: the file itself; a folder (covering everything inside it, including files added later); a tag or group set to "implies important" (e.g. Portfolio); or a saved view set to important (e.g. Best of 2024).
- A file is Important if any source says so. The info panel shows why, e.g. "Important via folder Trips/2024".
- Importance is stored on Drive as an app property on the file or folder, so it is the same on every computer. Keeping files on disk stays a separate per-computer choice (pin), but a computer can opt in to "keep important media offline", for example the Windows machine with the large drive.
- Filter with `is:important`; sort by importance.

**What importance changes**

| Work | Normal media | Important media |
| --- | --- | --- |
| Catalog details | Indexed | Indexed |
| Thumbnail | Fetched when scrolled into view; can be evicted | Fetched in the background as soon as marked; never evicted; ready at launch |
| Video reel | Made on first hover | Made in the background; never evicted |
| Folder and zip hover previews | Built on first hover | Pre-built; zip contents indexed |
| HEIC, MKV and other formats the browser can't show | Converted when opened | Preview-size, browser-ready copy made ahead |
| Full file | Streamed when opened | Streamed; kept offline on computers that opt in |

**The warmer**

The warmer is the background worker that prepares important media. All background work shares one queue with four priorities, and every Drive call still goes through the rate limiter:

1. Interactive: open, stream, hover, single edits.
2. Jobs you started: extract, export, bulk tag, upload.
3. Warming important media.
4. Upkeep: indexing, reels for pinned and local files.

- A lower priority pauses while a higher one has work. Warming uses at most half the rate budget, so it never slows what you are doing.
- At launch, after the changes check, the warmer compares the important set with the cache and queues only what's missing: new marks, files changed elsewhere, or a cleared cache. Items already prepared cost nothing.
- Marking something important queues it at once. Unmarking returns its cached items to normal eviction.
- Prepared items for important media sit in a protected part of the cache that is never evicted; normal items share the capped, oldest-first part.
- **Budget meter.** Settings show the important set's size and cost: item count, protected cache size, and the estimated download to prepare what's missing (a reel for a cloud video downloads roughly 10–100 MB). Past a soft limit (default 20,000 items or 10 GB of protected cache), Triptych shows the cost before marking a large folder or rule, so importance can't quietly grow into the whole Drive.

```mermaid
flowchart TB
  S1["Marked on file<br/>hotkey I or the star"] --> EFF
  S2["Marked on folder<br/>covers its contents"] --> EFF
  S3["Tag or group rule<br/>e.g. Portfolio"] --> EFF
  S4["Saved view rule<br/>e.g. Best of 2024"] --> EFF
  EFF["Effective importance<br/>Important if any source says so<br/>stored on Drive, same everywhere"] --> W
  W["Warmer, priority 3 of 4<br/>queues only what is missing<br/>at most half the rate budget"]
  W --> O1["Thumbnail ready<br/>never evicted"]
  W --> O2["Video reel made<br/>instant on hover"]
  W --> O3["Previews built<br/>folders, zips, HEIC"]
  W --> O4["Kept offline<br/>opt-in per computer"]
```

Normal media skip the warmer entirely: their thumbnails, reels and previews are made the first time you scroll to or hover over them.

## Quick actions and hotbar

Triage is the core loop: one keypress per file to tag, trash, rename or move it, with the viewer advancing to the next file automatically. Every action is on a hotbar and has a hotkey, and every action can be undone.

**Hotbar** (along the bottom of every view; H toggles it)

- **Favorite tags.** Up to 9 chips, labeled with their hotkey (1–9). Click or press to toggle. Drag to reorder; right-click to unpin.
- **All tags.** A dropdown with type-to-search listing every other tag, plus "Create tag". Opens with T.
- **Trash.** Trash icon; Delete or Backspace.
- **Rename.** Pencil icon; F2 or R.
- **Move.** Folder icon; M opens a folder picker with recent destinations at the top.
- **Add to project.** P adds the file to the open project's next empty panel.
- **Undo.** Ctrl/Cmd+Z, with a toast after each action that also has an Undo button.
- **Favorite.** Star icon; F. Shows filled when the file is Important from any source.

**Hotkeys** (all remappable in settings)

| Key | Action |
| --- | --- |
| ← / → | Grid: move selection. Focus view: previous / next item in the folder |
| 1–9 | Toggle favorite tag 1–9 |
| T | Open all-tags dropdown |
| Delete, Backspace | Trash file |
| F2, R | Rename file |
| M | Move to folder |
| P | Add to open project |
| Space | Play / pause video |
| Ctrl/Cmd+Z; Ctrl/Cmd+Y or Ctrl/Cmd+Shift+Z | Undo / redo |
| A | Toggle auto-advance |
| ? | Show hotkey cheat sheet |
| E | Extract zip to Drive |
| ↑ / ↓ | Grid: move selection by row. Focus view: up out to the containing folder / down into the selected folder or zip |
| Enter / Esc | Open focus view / back to the grid |
| F | Toggle Favorite (★) |
| D | Download the selection |
| Shift+A | Archive to Drive |
| Shift+E | Extract zip and archive it |
| L | Lock |
| Ctrl/Cmd+A | Select all in the current view |
| Ctrl/Cmd+X, C, V | Cut, copy, paste files |
| Shift+N | New folder |
| / or Ctrl/Cmd+F | Focus the search bar |
| \\ / H | Toggle sidebar / toggle hotbar |
| Alt+← / Alt+→ (Cmd+\[ / \] on Mac) | Back / forward in navigation history |

**Behavior**

- **Auto-advance** (default on for trash and move; off for tagging, since files often get several tags). The setting is per action.
- **Trash without friction.** A single file is trashed with no confirmation; undo restores it. Trashing 10 or more selected files asks once.
- **Where trash goes.** Local files move to `.triptych/trash/` first, so undo is instant. They go to the OS trash when the app quits, so every trash in a session can be undone. Files that live on Google Drive, including ones synced to this computer, always go to Drive's trash (kept 30 days), never the OS trash.
- **Rename.** Inline field over the filename with the name selected and the extension kept. A name that already exists is rejected with an inline error. Tags and project references follow the file.
- **Batch rename.** With several files selected, rename with a pattern such as `beach_{n:03}` or `{date}_{name}`, with a live preview before applying.
- **History.** Every action is listed in Edit › History; see Selection and undo.

## Selection and undo

Selection works like Finder and Windows Explorer, every action applies to the whole selection, and every action since launch can be undone and redone.

**Selecting** (Ctrl on Windows and Linux, Cmd on Mac)

| Input | Effect |
| --- | --- |
| Click | Select one item |
| Ctrl/Cmd+click | Add or remove one item |
| Shift+click | Select the range from the last clicked item |
| Ctrl/Cmd+Shift+click | Add a range to the selection |
| Drag on empty space | Rubber-band select; with Ctrl/Cmd, add to the selection |
| Ctrl/Cmd+A | Select everything in the current view, including items not yet scrolled into view |
| Shift+arrow keys | Extend the selection |
| Esc | Clear the selection |
| Right-click | Context menu with every action for the selection |

- "Select all" in a 50,000-item view is stored as the view's query plus exceptions, not 50,000 IDs, so it is instant. Ctrl/Cmd+click after it removes single items.
- The status bar shows the count and total size of the selection.
- In the grid, arrow keys move the selection by item and by row, like a file explorer. In focus view they navigate as described under Focus view.

**Mass actions** — everything the hotbar, menus or hotkeys can do to one item works on a selection: tag and untag, mark important, rename by pattern, move, copy, trash, extract zips, add to a project, save copies. Large batches run in the background queue with progress and cancel.

**File explorer basics**

- Cut, copy and paste between folders: Ctrl/Cmd+X, C, V. Copying a Drive file makes a Drive copy, which counts toward the 750 GB daily upload limit.
- Drag and drop onto a folder (in the grid, breadcrumb or sidebar) moves; hold Alt (Option on Mac) to copy.
- New folder: Shift+N. Ctrl/Cmd+N and Ctrl+Shift+N belong to the browser and can't be used.
- Rename F2, trash Delete or Backspace (also Cmd+Backspace on Mac), open Enter, info panel toggled from the hotbar.

**Undo and redo**

- Ctrl/Cmd+Z undoes; Ctrl/Cmd+Y or Ctrl/Cmd+Shift+Z redoes, on both systems.
- History covers every action since the app started: tag changes, importance, rename, move, copy, trash, extract, upload, project edits and duplicate cleanups. A batch (for example tagging 2,000 files) is one step.
- How each action is reversed: trash → restored from Drive's trash or Triptych's local trash folder; copy, extract and upload → the new files go to trash; rename and move → changed back; tags and importance → previous values restored.
- History lasts until you quit. It survives auto-lock (stored in the encrypted catalog) and is cleared on Quit.
- If a file was changed elsewhere after the action (on another computer or the Drive website), undoing that step skips the file and says why, instead of overwriting the newer change.
- An Edit › History panel lists every step with its time and file count; clicking a step undoes back to it.
- The only actions that can't be undone are "Delete forever" in Drive trash and emptying local trash at quit; both are stated in their confirmation.

## Archives (zip)

Triptych can open a zip on Drive like a folder, preview the media inside without downloading the whole zip, and extract it into real Drive files that then behave like any other media.

**Browse without downloading**

- A zip's table of contents sits at the end of the file. Triptych reads it with one or two range requests, so opening a 20 GB zip costs a few KB of transfer, not 20 GB.
- The zip opens as a virtual folder in the grid. Media inside gets thumbnails, and opening one fetches only that entry's bytes from Drive and decompresses it.
- Zip tiles show a badge with the number of images and videos inside. An optional background job reads the table of contents of every zip in the catalog so these counts and contents are searchable; it costs one or two small requests per zip.
- Items inside a zip can be viewed but not tagged, renamed or placed in projects until they are extracted.
- **Hover preview.** Resting the mouse on a zip tile for 400 ms opens the same popover as a folder with a 3×3 grid of thumbnails sampled evenly through the zip, "+N more", counts of images, videos and other files, and the total size. Image thumbnails come from the start of each entry: most photos carry a small embedded preview in their first 64 KB, and a compressed entry can be decompressed from its start, so a full photo is rarely downloaded. Videos show a placeholder with their duration until extracted or previewed. A preview costs up to nine small range requests and is cached (encrypted on vault machines), so the next hover is instant.
- **Full-size preview.** Selecting a zip in focus view shows the whole contact sheet (see Focus view).

**Extract to Drive**

- "Extract" (hotbar icon, hotkey E) unpacks into a new Drive folder named after the zip, next to it, recreating the zip's internal folders. Options: media only (default) or everything.
- Drive can't unzip on its own servers, so Triptych streams each entry from Drive, decompresses it in memory, and uploads it as a new file. Nothing is written to disk in plain form; on a vault machine, temporary data stays in RAM.
- Extraction runs in the background queue with progress, cancel and resume. Each entry is one upload, so a cancelled job picks up where it stopped.
- Re-extracting skips entries already present in the target folder with the same checksum.
- After a successful extraction, Triptych offers to move the zip to Drive's trash (recoverable for 30 days). It never deletes a zip on its own.
- Uploads count toward Drive's 750 GB per day limit; very large archives may take more than a day and resume automatically.

**Formats and safety**

- v1 supports .zip, including Zip64 for archives and entries over 4 GB, and password-protected zips (Triptych asks for the password; it is not stored).
- .7z, .rar and .tar.gz are later. Most of them compress everything as one stream, so they can't be browsed without downloading the whole file.
- File names are decoded correctly whether the zip uses UTF-8 or the old DOS encoding, and names that try to escape the target folder (`../`) are rejected.
- A zip bomb guard stops extraction when an entry expands beyond 100× its compressed size or the total passes a set limit, and asks before continuing.

## Duplicates

Triptych finds exact duplicates (byte-for-byte identical files) across all of Drive and every local folder, shows where each copy lives, and resolves a group in one click. Finding them downloads nothing.

**How duplicates are found**

- Drive stores a checksum for every uploaded file, and the catalog already has it from indexing. Local files are hashed the same way in the background by the indexer.
- Files with the same checksum and the same size are one duplicate group. That is a single query on the catalog, so the Duplicates view is always current; new duplicates appear as soon as the changes feed or the indexer sees them.
- Copies across sources count: a local file that is also on Drive shows as a duplicate pair.
- Items still inside zips are not compared until extracted. Similar-looking but different files (resized, re-encoded) are not duplicates.

**Duplicates view** (sidebar)

- One row per group: thumbnail, file size, number of copies and space wasted. Sorted by space wasted, largest first.
- Expanding a group lists every copy with its full path, source (Drive or local), modified date, tags, importance and the projects that use it. Click a path to open its folder.
- Tiles elsewhere carry a small duplicate badge, and `is:duplicate` finds them in search.

**Resolving**

- Per group: click "Keep" on one copy; the others go to trash.
- In bulk: choose a rule (keep the oldest, the newest, the shortest path, the copy inside a chosen folder, or the copy with the most tags), preview what will be kept and trashed, then apply to all groups or the selected ones.
- Before trashing, the kept copy gets the union of all copies' tags and importance, and projects that used a trashed copy are pointed at the kept one. Both are on by default.
- A cleanup is one undo step.

**Where deleted files go**

- A file that lives on Google Drive goes to Drive's trash (kept 30 days), including Drive files synced to this computer. Their local copies are removed by sync, not sent to the OS trash.
- A file that lives only on this computer (a local folder source) goes to Triptych's local trash folder, so it can be undone, and then to the OS trash when the app quits.
- This rule applies everywhere in Triptych, not only in the Duplicates view.

## Sort and filter

The library sorts and searches on the server, so results come back in under 200 ms at 50,000 files. Sort and search stay in place as you move between a view and focus view.

**Sort by** (ascending or descending)

| Field | Notes |
| --- | --- |
| Name | Natural order: img2 comes before img10. |
| Type | Images, then videos; within each, by extension. |
| Date modified | File system date. |
| File size | Bytes. |
| Duration | Videos only; images sort last. |
| Resolution | Width × height in pixels. |
| Aspect ratio | Width ÷ height. Useful for finding media that fits a panel. |
| Tag count | Number of tags on the file. |
| Random | Seeded, so the order holds until you reshuffle. |
| Date taken | From photo or video metadata; falls back to date modified. |
| Importance | Important first. |

**Filter panel.** A point-and-click way to build a search: each filter set here appears as a chip in the search bar, and the two always match (see Search).

- **Tag rule.** A builder with AND, OR and NOT; for example, it writes `(tag:beach OR tag:lake) -tag:blurry` into the search bar.
- **Untagged only.** Shortcut for files with no tags.
- **Type.** Images, videos, or both, plus specific extensions.
- **Orientation.** Portrait, landscape, square (within 5%).
- **Dimensions.** Minimum or maximum width and height.
- **Duration.** A range for videos, e.g. 0–30 s.
- **File size.** A range.
- **Folder.** Limit to one or more subfolders.
- **Name search.** Substring match on the filename.
- **Importance.** Important only, normal only, or both. In rules: is:important, group:People, People/Family/\*.

**Saved views.** Save a sort + filter combination under a name ("Unsorted portraits") and reopen it from the sidebar. A saved view's tag rule uses the same syntax as auto-placement rules.

## Search

The search bar takes plain words, a small query language, or both mixed: `beach tag:rating:1 tag != h` finds files with "beach" in the name, tagged 1 in the Rating group, and not tagged h. Results fill the main area like a folder, so they can be sorted, selected, acted on and saved as a view.

**Basics**

- Plain words match file and folder names: word prefixes, ignoring case and accents. `beach sunset` needs both words.
- Terms side by side must all match. `OR` (or `|`) matches either; `NOT`, `-` or `!` in front excludes; parentheses group: `(beach OR lake) -blurry`.
- Quotes keep spaces together: `name:"day one"`, `tag:"New York"`.
- `*` is a wildcard: `name:IMG_*`.
- Spaces around operators are optional: `tag:rating:1`, `tag : rating : 1` and `tag = rating/1` mean the same thing.
- Field names, keywords and tag names ignore case.

**Operators**

| Operator | Meaning | Examples |
| --- | --- | --- |
| `:` or `=` | equals, or has the tag | `tag:h`, `type=video` |
| `!=` | not equal, or doesn't have the tag | `tag != h`, `ext!=gif` |
| `is`, `is not` | same as `=` and `!=`, for reading naturally | `tag is h`, `tag is not h` |
| `<` `<=` `>` `>=` | compare numbers, sizes, durations, dates, numeric tags | `size>500MB`, `tag:rating>=4` |
| `..` | inclusive range | `taken:2024-06..2024-08`, `width:1920..3840` |

**Fields**

| Field | Values | Examples |
| --- | --- | --- |
| `name` | text, wildcards | `name:IMG_*` |
| `tag` | tag path; group levels split by `:` or `/` | `tag:rating:1`, `tag:People/Alice` |
| `group` | any tag in a group or its subgroups | `group:People`, `group != Status` |
| `type` | image, video, zip, folder | `type:video` |
| `ext` | file extension | `ext:heic` |
| `in` | folder path, including subfolders; `here` = current folder | `in:"Trips/2024"`, `in:here` |
| `source` | drive, local | `source:local` |
| `size` | KB, MB, GB | `size>1GB` |
| `duration` | s, m, h or m:ss | `duration:10s..2m` |
| `width`, `height` | pixels | `width>=3840` |
| `res` | 720p, 1080p, 4k | `res:4k` |
| `aspect` | w x h or decimal | `aspect:16x9`, `aspect>1.5` |
| `orientation` | portrait, landscape, square | `orientation:portrait` |
| `taken`, `modified`, `created` | date, year, month, relative (7d, 3m), today, yesterday | `modified<7d`, `taken:2023` |
| `camera` | make or model from photo metadata | `camera:sony` |
| `project` | used in that project | `project:"Summer reel"` |
| `inzip` | include items inside zips (off by default) | `inzip:yes beach` |

**Flags** take the form `is:<flag>`: `is:important`, `is:untagged`, `is:image`, `is:video`, `is:zip`, `is:folder`, `is:duplicate`, `is:cloud`, `is:cached`, `is:synced`, `is:local`, `is:portrait`, `is:landscape`, `is:square`. Exclude one with `-is:video`.

**Grammar**

```
query    = or_expr
or_expr  = and_expr { ("OR" | "|") and_expr }
and_expr = unary { ["AND"] unary }
unary    = ("NOT" | "-" | "!") unary | "(" or_expr ")" | term
term     = filter | flag | text
filter   = field [ws] op [ws] value
flag     = "is" [ws] ":" [ws] name
op       = ":" | "=" | "!=" | "is not" | "is" | "<=" | ">=" | "<" | ">"
value    = quoted | range | word
range    = word ".." word
word     = characters up to whitespace or ")"; may contain ":" and "/"
text     = quoted | word
```

**Parsing rules**

- A term is a filter only when it starts with a known field name followed by an operator; anything else is plain text. To search for the word "tag" itself, quote it: `"tag"`.
- After a field's operator, the rest of the term is the value, colons included. In `tag:rating:1` the first `:` is the operator and `rating:1` is the tag path Rating › 1.
- `is` is an operator after a field (`tag is h`) and a flag prefix at the start of a term (`is:video`).
- A tag path can be shortened to any unique ending: `tag:alice` finds People › Family › Alice when only one Alice exists. If several do, autocomplete asks which.
- Mistakes never block search. An unknown field, bad value or unbalanced parenthesis is treated as plain text and underlined with a hint.

**While typing**

- Recognized filters become colored chips in the bar; click a chip to edit or remove it.
- Autocomplete suggests fields, operators, tag paths with their groups, folder paths and values from the catalog, each with a match count.
- Results update as you type, 150 ms after the last keystroke.
- Scope is the whole library by default, like Drive. A toggle next to the bar, or `in:here`, limits it to the current folder.
- Recent searches appear under the bar. "Save as view" keeps a query in the sidebar; saved views and auto-placement rules use this same language.

**How it runs**

- The parser turns a query into a syntax tree, compiled to one SQL query on the local catalog: names through a full-text index, other fields through indexed columns, groups expanded to their tag IDs.
- Search makes no Drive requests, so cloud-only files are found exactly like local ones. Target: results in under 200 ms at 50,000 files.
- The parser is its own module with a test suite of example queries and their expected trees, shared by search, saved views and auto-placement.

## Projects

A project is an ordered list of slides. Each slide uses a layout made of panels, and each panel holds one image or video. A project with one slide is a single triptych.

**Managing projects.** The Projects view in the sidebar lists every project with a thumbnail of its first slide. Create, rename, duplicate and delete projects there; deleting is undoable like any action. Opening a project makes it the open project, named on the hotbar, and changes save automatically.

**Project settings**

- Canvas size and aspect ratio: 16:9 (1920×1080) by default; 4:3, 1:1, 9:16 and custom sizes too.
- Background color, gap between panels (px), and outer margin.
- Default fit for panels: cover (crop to fill) or contain (letterbox).
- Default image duration, for slides with no video (5 s).

**Layouts**

- Presets: 2-up, 3-up, 4-up row, 2x2 grid, 1 large + 2 small stacked, 3 stacked vertically.
- Custom: a grid editor where you split panels horizontally or vertically and drag the dividers. Custom layouts can be saved and reused across projects.
- You can change a slide's layout after filling it. Media stays in panel order; panels left over are kept in a tray rather than dropped.

**Manual placement**

- The editor shows the library (with its filters) on one side, the slide canvas in the middle, and a strip of slides along the bottom.
- Drag media from the library into a panel, or select several files and choose "Fill slide" to place them in order.
- Per panel: fit (cover/contain), focal point for cropping (drag to set), rotation in quarter turns, horizontal and vertical flip, zoom (100–500%, centered on the focal point), mute, and, for videos, an in and out point. These change only how the project shows the media, never the file.
- Reorder slides by dragging; duplicate or delete slides.
- **Deleted sources.** If a placed file is deleted or trashed, its panel is left empty with a "Source deleted" marker. Nothing refills it on its own. "Auto-fill" on the panel fills it from the panel's rule (or asks for one), and "Auto-fill empty panels" does the whole project.

**Slide timing**

- A slide with videos lasts as long as its longest video (between in and out points).
- Shorter videos either loop or freeze on their last frame; this is set per panel and defaults to loop.
- Images stay up for the whole slide.
- A slide with no videos uses the project's default image duration.
- Any slide can override its duration. A video longer than the override is cut off at the slide's end.
- Audio: when several videos play at once, only the earliest to start is heard; videos that start together go by panel order, left to right. When it ends or freezes, audio passes to the earliest-started video still playing. A looping video keeps its place. Each panel has its own unmute toggle to hear more than one at a time. Exports follow the same rule.

## Auto-placement

Auto-placement fills panels from tag rules: each panel in a layout gets a rule and a pick order, and Triptych fills one slide, a set number of slides, or keeps going until matches run out.

**Per-panel settings**

- **Rule.** Written in the search language (see Search). Example: left panel `is:portrait tag:sunset`, middle `type:video tag:beach`, right `is:portrait tag:sunset`.
- **Pick order.** Random (seeded), by name, by date, or by duration.
- **Inherit library filter.** Optional: also apply the library's current filter to every panel.

**Run settings**

- **Scope.** Fill the current slide, append N slides, or append slides until any panel's rule has no matches left.
- **No repeats** (default on). A file appears at most once per project. When it's off, files repeat only after every match has been used.
- **Shared pools.** When two panels have the same rule, they draw from one pool, so the same file never shows twice on one slide.
- **Keep manual picks.** Panels the user filled by hand, or locked, are never replaced on a re-run.

**Review and adjust**

- Generated slides open in the editor like any others. Each panel has a "Swap" button that replaces its media with the next match for its rule.
- "Reshuffle" re-runs with a new seed on every unlocked panel.
- When a rule matches nothing, the panel is left empty with a warning that names the rule, instead of failing the whole run.
- Before running, the dialog shows how many files each rule matches and how many full slides that makes.

## Playback and export

Every project plays in the browser. Which export formats are offered depends on what the project contains; the dialog suggests the best fit and shows the others too.

**Browser playback**

- Fullscreen player using the slide timing rules. Space to pause, arrow keys to skip slides, Esc to exit.
- Videos in a slide start together; looping and freezing follow each panel's setting.
- Optional crossfade between slides (0–1 s, default off).

**Export formats**

| Project contains | Suggested export | Also offered |
| --- | --- | --- |
| One slide, images only | Single image (PNG or JPEG) | PDF (1 page) |
| Several slides, images only | PDF, one page per slide | MP4 slideshow; ZIP of PNG/JPEG per slide |
| Any slide with a video | MP4 (H.264 + AAC) | WebM; ZIP of poster frames per slide |

**Export settings**

- Resolution: the project canvas size by default, with 720p, 1080p and 4K presets for video.
- Video: frame rate (30 fps default), quality preset, crossfade on or off.
- PDF: page size follows the canvas aspect ratio; image quality setting.
- Image: PNG (lossless) or JPEG (quality 1–100).

**Behavior**

- Exports run in the background with a progress bar and a cancel button; you can keep using the app meanwhile.
- Output goes to the Drive folder Triptych Exports by default. Saving locally asks for a folder (or uses one set in Settings); a local export is a normal, unencrypted file.
- The exported output must match browser playback: same crop, fit, focal point, gaps and timing.
- Video exports use the playback audio rule: only the earliest-started video is heard unless other panels are unmuted.

## Google Drive

Triptych connects to Google Drive through the Drive API and treats My Drive as a library you can browse and search without downloading anything. Folders chosen for local sync in Settings are kept on disk, encrypted, and synced both ways. Tags, importance and projects are stored on Drive itself, so every computer sees them.

**Options considered**

| Approach | How it works | Pros | Cons |
| --- | --- | --- | --- |
| Drive API, built in (recommended) | Triptych calls the Drive API directly | Browse all of Drive using Drive's own thumbnails and metadata; pull or pin per folder; tags saved on the Drive file; file IDs stay the same through renames and moves | Most work to build; needs Google OAuth setup (see Risks) |
| Drive for desktop folder | Open the folder that Google's desktop app mounts as a normal library | No Drive code in Triptych; Google handles sync | Indexing a streamed folder downloads every file to make thumbnails; a SQLite database in a synced folder risks corruption; no Linux client; tags exist only locally |
| rclone | Triptych runs rclone to copy or mount Drive folders | Mature sync engine; works with other cloud services too | Separate install and setup; no thumbnails or metadata without downloading; tags exist only locally |

**Connecting**

- Sign in once through Google's OAuth flow in the browser. The refresh token is stored as a file in the data volume, readable only by your user account. One Drive account in v1.
- Synced and cached Drive files are kept in the blob store (its location is set in Settings) as encrypted blobs with random names, not as a mirror of Drive's folders. They are reachable only through Triptych; to add new files to Drive, use Upload.

**Browsing without downloading**

- A folder tree shows My Drive. The grid fills from Drive's thumbnails and metadata (dimensions, video duration, size, type), so sort and filter work on files that aren't on disk.
- Each thumbnail has a badge showing its state: cloud only, cached or synced (diagram below).
- Opening a file in the viewer streams or downloads it on demand. Drive thumbnails can be missing for some videos and HEIC files; in that case Triptych downloads the file and generates one locally.

**Cache and local sync**

- **Cache.** With the full-file cache turned on in Settings, opened files stay on disk for faster repeat viewing. Cached files are evicted oldest-first when the cache goes over its limit (off in remote-only mode; 20 GB when turned on).
- **Local sync.** Local sync is set up only in Settings: pick the local directory, then all of My Drive or chosen folders to keep on disk and in sync. The grid shows each file's state but has no pin action. A pinned folder includes its subfolders and any files added to it on Drive later.
- **Stop syncing.** Removing a folder from local sync in Settings turns its files back into cached files, which are evicted as space is needed ("Free up space" removes them at once). Nothing is deleted from Drive.
- **Remote changes.** Triptych polls Drive's changes feed on start and every 60 s while running, and applies new, renamed, moved and trashed files.
- **Local changes.** Rename, move, copy, trash, tag and importance changes made in Triptych are applied to Drive.
- **Offline.** Actions queue up locally and are sent when the connection returns. A status indicator shows how many are waiting.
- **Storage.** Settings › Storage shows local space used by synced files, cached files and thumbnails, the cache limits, and a "Free up space" button.

**Remote-only mode (default for Drive)**

Triptych can replace the Drive web UI for media work without keeping any of your files on disk. Every feature in this PRD works remotely; local sync, set up in Settings, is optional, for offline work or heavy video projects.

| Feature | How it works with nothing downloaded | Trade-off |
| --- | --- | --- |
| Browse, sort, filter | Local catalog plus cached thumbnails | None |
| Tag, rename, move, trash | Drive API calls; the UI updates at once and syncs in the background | None |
| Auto-placement | Uses the catalog only | None |
| View an image | Fetched full size into memory when opened; the next and previous files are prefetched | Short wait on slow connections |
| View a video | Streamed with range requests; seeking works | Needs bandwidth close to the video's bitrate; 4K may buffer |
| Formats the browser can't play (HEIC, MKV, AVI) | Converted on the fly while streaming | Uses CPU on your machine |
| Project editing and playback | Panels stream like the viewer; the next slide is prefetched | A slide with three videos needs three streams at once |
| Export | ffmpeg and Pillow read sources streamed from Drive; the output is written to a temp file, uploaded to Drive, then deleted | Temporary disk space while exporting; slower on slow connections |
| Upload | Drag files into Triptych to upload them to the current Drive folder | None |
| Offline | Browse, sort, filter and tag with cached thumbnails | Viewing, playback and export need a connection |

- **What stays on disk:** the catalog (tens of MB for 50,000 files), the thumbnail cache (capped, default 2 GB), and temporary export files.
- **Still done in Drive's UI:** sharing and permissions, version history, and non-media files. Each file has an "Open in Drive" action for these.

**Rate limits and quotas**

Drive's quotas count requests, not gigabytes, so hundreds of GB of media is not a problem in itself. The only operation that hits a limit in practice is bulk-tagging thousands of files, which Triptych queues with a progress bar.

Drive allows 325,000 quota units per minute per user and 1,000,000 per minute per project, with no daily request cap. A list call costs 100 units, an edit 50, and a download 200 ([limits](https://developers.google.com/workspace/drive/api/guides/limits)).

| Operation | Cost | At Triptych's scale | Share of the per-user minute |
| --- | --- | --- | --- |
| Full index of 50,000 files | 100 per page of 1,000 | 50 pages = 5,000 units | 1.5%, once |
| Changes feed, polled every 60 s | 100 per poll | 100 units/min | under 0.1% |
| Open an image | 200 per file | Up to 1,625 opens/min | Not a constraint |
| Stream a 20 Mbps video in 8 MB chunks | 200 per chunk | About 19 chunks = 3,800 units/min | About 1% per video |
| Export reading 30 source files | 200 per file | 6,000 units | About 2% |
| Bulk-tag 10,000 files | 50 per file | 500,000 units | About 1.5 minutes at the full budget |

**How Triptych stays inside the limits**

- **One rate limiter for all Drive calls**, set to 80% of the per-user budget. Interactive actions (opening, streaming, a single tag) go ahead of background work (indexing, bulk edits, uploads).
- **Large video chunks.** The server fetches 8 MB ranges and serves the browser's small range requests from them, instead of passing each one to Drive.
- **Lean requests.** Every call asks only for the fields it needs, uses gzip, and groups metadata edits into batches of up to 100 ([performance](https://developers.google.com/workspace/drive/api/guides/performance)). A batch saves round trips, not quota: each call in it still counts.
- **Backoff.** A 403 "User rate limit exceeded" or a 429 is retried with truncated exponential backoff (1, 2, 4 … up to 64 s, plus jitter). Queued work resumes on its own; the user sees "Syncing, N waiting" rather than an error.
- **Thumbnails** load from Drive's thumbnail links only for tiles on screen and are cached, so scrolling the same folder twice costs nothing.

**Transfer limits**

- **Uploads:** 750 GB per user per day across My Drive and shared drives. This only matters when moving a large archive into Drive. Hundreds of GB would take more than one day whether it goes through Triptych or any other tool, so the upload queue pauses at the limit and resumes after 24 hours.
- **Downloads:** Google lists a 1 TiB per day egress quota per project, not yet enforced. Since your Triptych Cloud project is used only by you, that is far more than viewing and exporting need.

**Setup and cost**

The Drive API costs nothing for Triptych: the Standard Tier is free, never produces a charge, and needs no billing account or card ([usage tiers](https://developers.google.com/workspace/guides/quota-usage-tiers)). Paid Scaled Tier pricing applies only to projects that opt in to higher quotas, which Triptych doesn't need ([pricing](https://developers.google.com/workspace/guides/quota-pricing)).

One-time developer setup, about 15 minutes in the Google Cloud console:

1. Create a Google Cloud project. Free, no billing account.
2. Enable the Google Drive API.
3. Configure the OAuth consent screen, signed in with the personal Gmail account Triptych will use, in **Personal mode**. Personal mode apps need no verification, show no "unverified app" warning, and are not subject to the 7-day token expiry or the 100-user cap ([verification exceptions](https://support.google.com/cloud/answer/13464323), [publishing status](https://support.google.com/cloud/answer/15549945)). The choice is permanent for that project.
4. Create an OAuth client ID of type "Desktop app" and download its JSON file.
5. Point Triptych at that file once. The first run opens Google's consent page in the browser; after that, the refresh token saved in the data volume keeps you signed in.

If Triptych is ever shared with other people, Personal mode no longer fits. Each user could create their own project (bring your own client), or the app would need Google's verification, which for restricted Drive scopes includes an annual security assessment ([security assessment](https://support.google.com/cloud/answer/13465431)).

**Where tags and projects live, so they survive a re-pull**

- **Tags on each file.** Stored as private app properties on the Drive file itself, as compact tag IDs. Drive allows 30 private properties per file per app, each up to 124 bytes including the key ([Drive docs](https://developers.google.com/workspace/drive/api/guides/properties)), which is room for hundreds of tags per file.
- **Tag names, colors, favorites, saved views, layouts and projects.** Stored as JSON in Triptych's hidden app-data folder on Drive.
- **Local database.** `~/Triptych/catalog.db` is a cache built from Drive and local folders. Delete it, or sign in on another computer, and it rebuilds with every Drive tag and project intact.
- **Projects.** Each project is its own JSON file in the app-data folder, saved automatically on every change. Projects refer to Drive media by file ID and to local media by folder and checksum, so they survive renames and moves. On a computer without that local folder, those panels show "Not on this computer". Playing or exporting streams any Drive files needed.
- **Exports.** Can upload to a Drive folder (default `Triptych Exports`) as well as save locally.
- **Importance.** A private app property on the file or folder, next to its tag IDs.
- **Local folders' tags (backup).** A copy of each local folder's tags, keyed by file checksum, so a forgotten passphrase or lost folder database loses no tags.

**Conflicts**

- Triptych never edits file contents, so true content conflicts only happen when a file is changed somewhere else. The Drive version wins and the local copy is refreshed (checked by checksum).
- Tag edits merge per tag. If the same tag was added on one side and removed on the other, the newer change wins.
- Rename or move clashes: Drive's state wins and the local action is shown in the action log as not applied.
- Project edited on two computers at once: the later save wins, and the earlier version is kept as "\<name> (conflicted copy)".

```mermaid
stateDiagram-v2
  direction LR
  CloudOnly: Cloud only (details and thumbnail)
  Cached: Cached (on disk, can be evicted)
  Synced: Synced (on disk, synced both ways)
  CloudOnly --> Cached: open, with cache on
  Cached --> CloudOnly: evicted when cache is full
  Cached --> Synced: added to local sync in Settings
  CloudOnly --> Synced: added to local sync in Settings
  Synced --> Cached: removed from local sync
```

Tags and file actions sync in every state; only file contents depend on the state.

**Risks**

- **OAuth scope.** Browsing all of Drive needs the `drive` scope, which Google classifies as restricted ([scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)). The narrower `drive.file` scope only covers files picked through a file picker, which rules out browsing the whole Drive. In Personal mode, the restricted scope needs no verification while you are the only user.
- **Weekly sign-in in testing mode.** A personal Google Cloud project with an External consent screen in "Testing" gets refresh tokens that expire after 7 days ([OAuth docs](https://developers.google.com/identity/protocols/oauth2)), so you would sign in again every week. Resolved: a project created in Personal mode is exempt (see Setup and cost).
- **API quotas.** Handled by the rate limiter and queue above. Google's limits page also announces new Standard Tier limits from April 1, 2027; check whether they change the numbers above for a personal project before release.

## Runtime and startup

Triptych runs in a Docker container that lives exactly as long as the app. Everything it learns is saved to a folder on your computer, so only the first run reads your whole Drive; every later start costs one request.

```mermaid
flowchart TD
  R["Run ./triptych<br/>launcher starts Docker and opens the browser"] --> C["Container starts<br/>mounts ~/Triptych as /data"]
  C --> U["Unlock with passphrase"]
  U --> D{"Catalog on disk?"}
  D -- no --> F["First run: full index<br/>about 50 list requests, details only"]
  D -- yes --> L["Later runs: catch up<br/>1 request for changes since the saved token"]
  F --> S["Catalog saved to disk<br/>plus the new changes token"]
  L --> S
  S --> A["App ready<br/>grid reads the catalog, thumbnails on demand,<br/>changes checked every 60 s"]
  A --> Q["Quit<br/>server exits, container stops;<br/>next run starts from /data"]
```

The first run reads file details, not files. Later runs load the saved catalog and ask Drive only what changed.

**What the first run fetches**

- About 50 list requests for 50,000 files, each returning details for up to 1,000 files: name, folder, type, size, dimensions, video duration, dates, checksum, thumbnail link and Triptych's tags.
- No file contents. Roughly 1 KB of details per file, so 50,000 files make a catalog of tens of MB, not hundreds of GB.
- The details go straight into the SQLite catalog on disk, page by page. They are not held in memory; the grid queries the catalog as you scroll. The grid starts filling after the first page, before indexing finishes.
- At the end, Triptych saves Drive's changes token: a bookmark that means "everything up to now".

**Every later start**

- The catalog and thumbnail cache are already on disk, so the grid shows immediately.
- One changes-feed request asks "what changed since this token?" Drive returns only new, edited, moved and deleted files, including changes made on the Drive website or phone app. Triptych applies them and saves the new token.
- A full re-index happens only if the catalog is deleted or Drive rejects the saved token, which can happen after a long time offline.

**Docker lifecycle**

- **Start.** The `triptych` launcher script runs the container with `--rm`, waits for the server to answer, then opens `http://127.0.0.1:8010` (or the next free port) in your browser.
- **Stop.** The server is the container's main process. A Quit button in the app, or Ctrl+C in the launcher's terminal, stops the server; the container stops and removes itself. Closing the browser tab does not stop it.
- **Persistence.** The container's own filesystem is thrown away on every stop, so everything durable lives in a mounted volume: `~/Triptych` on your computer is `/data` inside the container. It holds `catalog.db`, the thumbnail cache, settings, the OAuth client file and the refresh token. The vault's blob folder can be a second mount elsewhere, such as a large hard drive (see Multiple computers).
- **Local folders.** Any local folder you add as a source must also be mounted into the container; the launcher adds a mount for each configured folder.
- **Ports.** The UI port is published on 127.0.0.1 only. The Google sign-in redirect uses a fixed localhost port that is published the same way during first sign-in.
- **Secrets.** Containers have no OS keychain, so the refresh token is a file in `/data` readable only by your user account. Docker is the only install requirement: the image bundles Python, ffmpeg and every library.
- **Source code.** The image is built from the source on your computer (`docker build`), so you can change code and rebuild; nothing is pulled from a registry.

**First run and updates**

1. Run the launcher. On first use it builds the Docker image from source (a few minutes), then opens the browser.
2. Create a passphrase: typed twice, with a strength meter and a warning that it can't be recovered. This one-time screen is the only pre-unlock screen with text; every later start shows the bare unlock screen. Drive data is safe either way.
3. Connect Google Drive: give Triptych the OAuth client file from Setup and cost, then approve access on Google's consent page.
4. Optionally add local folders and set up local sync in Settings, now or later.
5. Indexing starts, and the home view fills as pages arrive.

- **Second computer:** steps 1 to 3 again, with the same passphrase; tags and projects appear from Drive.
- **Updating:** pull the new source and run the launcher, which rebuilds the image. Catalog schema changes are applied right after unlock, after an automatic backup of the catalog (see Development workflow).

## Multiple computers

Triptych runs the same Docker image on macOS and on Windows through WSL 2, and every computer sees the same tags, projects and file actions because they live on Drive. Each computer keeps only its own rebuildable catalog and cache.

| Data | Where it lives | Shared across computers |
| --- | --- | --- |
| Media files | Google Drive | Yes |
| Tags | App properties on each Drive file | Yes |
| Tag names, favorites, saved views, layouts, projects, settings that follow you | Triptych's app-data folder on Drive | Yes |
| Catalog, thumbnail cache, pinned and cached files | Each computer's `/data` volume | No; rebuilt from Drive |
| Machine settings (cache size, pinned folders, data location) | Each computer's `/data` volume | No |

- **Using two computers at once** works: each one's changes feed picks up the other's edits within 60 s, and the conflict rules above apply.
- **Pinning is per computer.** The Mac can stay remote-only while the Windows machine pins all of My Drive.
- **Use the same passphrase on every computer.** Each computer has its own vault, but local folders' tags are encrypted with the passphrase, so a folder moved between computers opens only where the same passphrase is used.

**One server for every computer**

Instead of running Triptych on each computer, one always-on machine can run `./triptych serve` and every other computer uses it from the browser (design in `docs/central-server.md`).

- The server holds the only vault, catalog and local copies, and runs every task. Other devices keep nothing.
- The passphrase is set once on the server, using a setup code the launcher prints. Every browser signs in with it; being able to reach the server is never enough on its own.
- Locking from any device locks the server and signs out every browser at once. The server locks when no signed-in device has had keyboard or mouse input for the auto-lock time; open tabs and running jobs don't count.
- Jobs show on every device with the device that started them. Locking stops running jobs; exports and extractions continue after the next unlock.
- The server answers only on loopback, behind an HTTPS proxy, and refuses requests for any other host name and cross-site writes.

**Windows and WSL specifics**

- Run Docker inside WSL 2 (Docker Desktop with the WSL backend, or Docker Engine installed in the distro). The same bash launcher works on both systems.
- **Two storage locations.** `/data` (catalog, thumbnail cache, settings, token: tens of MB plus the capped cache) stays on WSL's own Linux filesystem on the C: SSD. The vault's encrypted blobs, the only part that grows to hundreds of GB, go in a separate, configurable folder that can sit on the D: hard drive. SQLite never runs on a Windows drive, where its file locking is unreliable. On macOS both default to `~/Triptych`.
- **Blob folder on D:.** Default `/mnt/d/Triptych/vault`, mounted into the container. Windows drives reached through `/mnt` are slow mainly for file operations and many small reads; blobs are large and read in 1 MiB chunks, so the hard drive's own speed is likely the limit. A benchmark in milestone 3 confirms this. If streaming from `/mnt/d` is too slow, the fallback is a dedicated virtual disk file on D: mounted into WSL (`wsl --mount --vhd`), which gives Linux-filesystem speed while WSL itself stays on the SSD.
- **No native Windows build.** Running outside Docker on Windows would add a second runtime to package and test (SQLCipher, ffmpeg, paths, file watching) with no speed gain, since Docker on Windows runs on WSL 2 anyway.
- The Windows browser reaches `http://127.0.0.1:8010` inside WSL through WSL 2's localhost forwarding; no extra setup.
- **Closing the browser tab never stops Triptych.** It runs until you press Quit or Ctrl+C, and you can reopen the URL at any time.

## Encrypted local vault

With the vault turned on, everything Triptych writes to disk is encrypted: when Triptych is closed, nobody can see file names, types, thumbnails or contents. It costs about one extra milestone. It works only because Triptych manages the local copy itself; mirroring Drive with Google Drive for desktop would leave plain files on disk.

**How it works**

- **Unlock on start.** The app opens on the unlock screen (see Visual design): a blank background with only a blinking cursor in the center and an asterisk per typed character. While locked, the server answers only the unlock page. Your passphrase is turned into a key with Argon2id, and the key is kept only in memory, never on disk. Quit, Ctrl+C, a crash or a power cut all leave the vault locked.
- **Catalog.** The SQLite catalog (names, folders, tags, metadata) is encrypted with SQLCipher.
- **Files and thumbnails.** Each is stored as an encrypted blob with a random ID for a name and no extension. Blobs are encrypted in 1 MiB chunks with AES-256-GCM, so a video can stream and seek by decrypting only the chunks it needs.
- **Google sign-in token.** Stored inside the vault, so a locked computer can't reach your Drive either. Nothing syncs until you unlock.
- **Exports and ffmpeg.** ffmpeg reads sources from an internal localhost endpoint that decrypts on the fly. Temporary files go to a RAM-only tmpfs inside the container. A plain file exists only where you save an export.
- **Browser.** Media and thumbnails are served with `Cache-Control: no-store`, and URLs use random IDs instead of file names, so the browser's cache and history reveal nothing.
- **Logs** never contain file names or paths.
- **Forgotten passphrase.** The local vault can't be opened, but nothing is lost: delete it and re-pull from Drive, where tags and projects also live. Local folders' tags are restored from their backup copy on Drive.
- **Per computer.** On by default on every computer: even in remote-only mode, the catalog and thumbnails would otherwise expose names and images.
- **Auto-lock.** After 5 minutes without keyboard or mouse input in any Triptych tab (adjustable in Settings), Triptych locks: the key is wiped from memory, every tab is replaced by the passphrase prompt, and sync, warming and exports pause until you unlock. A playing video or slideshow counts as activity.

**What someone sees on disk while Triptych is closed**

The blob folder on D: (the folder name is your choice; it need not say Triptych):

```
D:\Triptych\vault\
  00\  01\  02\  …  fe\  ff\          256 folders, named by the first two characters of each ID

D:\Triptych\vault\3f\
  3f9a1c07e2b84d6f9a0e5c1b7d2f4e88       File    4,812 KB
  3fd20b6e91c4478aa3e0f5d2c8b17a90       File    2,341,907 KB
  3f07e5a2d9b1436c8f4e2a6d0c9b5e13       File    812 KB
```

The data folder inside WSL (reachable from Windows Explorer at `\\wsl.localhost\<distro>\home\<you>\Triptych`):

```
catalog.db      encrypted; names, tags, settings and the Google token are all inside
thumbs\         same sharded layout of encrypted blobs
vault.json      format version and the passphrase salt; nothing about your files
```

- Every file has no extension, so Windows shows the type as "File", offers no preview or thumbnail, and asks which app to open it with. Opened in any app, it is random bytes.
- Windows Search and antivirus can scan the files but find nothing readable.
- Modified dates are all set to one fixed date, so they don't reveal when files were pulled.
- **Sizes stay visible**, about the same as the originals. A 2.3 GB blob is probably a video. An optional setting pads sizes up to the next 5% step, at up to 5% extra disk space; it is off by default.

**While Triptych is open** the disk looks exactly the same. Triptych decrypts only in memory, chunk by chunk, to serve the browser; it never mounts a decrypted drive or writes plain copies, so Explorer still shows only encrypted blobs. The decrypted view exists only inside Triptych's browser tab, which needs the per-session token from the launcher. To get a normal file out on purpose, "Save a copy" in the viewer writes a plain file to a folder you choose.

**What it can't hide or protect**

- **Visible while locked:** that Triptych is installed, where its vault is, how many encrypted blobs there are, their approximate sizes and their modified times. Hiding those would need padding or one huge container file, which wastes space and slows sync.
- **While unlocked:** anyone using your logged-in computer can use Triptych until it auto-locks. Malware running on the computer can read what Triptych reads.
- **Swap and hibernation files** can hold decrypted data from memory. Turning on FileVault (Mac) and BitLocker (Windows) closes that gap.
- **Local folder sources** stay as your own plain files; the vault covers what Triptych stores.
- **Drive itself** is unchanged: files stay readable through your Google account as usual.

**Alternatives considered**

- **FileVault or BitLocker alone** protects data only while the computer is off or locked; anyone logged in sees every file.
- **A VeraCrypt volume mounted by the launcher** hides everything while closed, but while open the whole volume is readable by any app, and it needs a separate install with admin rights.
- **Cryptomator** encrypts the files on Drive, which isn't the goal here.

**Cost to build:** three libraries (sqlcipher3, cryptography, argon2-cffi). The catalog uses SQLCipher from milestone 1, so it never needs migrating; blob encryption ships with Drive pinning. On CPUs with hardware AES, encryption is far faster than disk or network, so it shouldn't be noticeable.

## Settings

Every configurable option lives on one Settings page, opened from the sidebar. Remote-only is the default, and Settings is the only place to set up a local sync directory. Settings that follow you are stored on Drive; the rest are saved per computer in the encrypted catalog.

| Area | Setting | Default | Applies to |
| --- | --- | --- | --- |
| Security | Encrypted vault | On | This computer |
| Security | Auto-lock after inactivity | 5 minutes | This computer |
| Security | Change passphrase | — | This computer |
| Security | Pad blob sizes to 5% steps | Off | This computer |
| Google Drive | Connected account, sign out | — | This computer |
| Google Drive | Mode: remote-only or local sync | Remote-only | This computer |
| Google Drive | Local sync directory (only set here) | None | This computer |
| Google Drive | What to sync: all of My Drive or chosen folders | — | This computer |
| Google Drive | Keep important media offline | Off | This computer |
| Google Drive | Full-file cache and its size | Off; 20 GB when on | This computer |
| Google Drive | Changes check interval | 60 s | This computer |
| Google Drive | Share of rate budget for background work | 50% | This computer |
| Storage | Thumbnail cache size | 2 GB | This computer |
| Storage | Important set soft limit and budget meter | 20,000 items or 10 GB | All computers |
| Storage | Space used, Free up space | — | This computer |
| Previews | Hover previews | On | All computers |
| Previews | Reel clip length and maximum clips | 1.5 s; 10 | All computers |
| Previews | Pre-make reels for tiles on screen | Off | This computer |
| Tags | Groups, tags, colors, favorites, implies-important | — | All computers |
| Triage | Hotkey map | Defaults above | All computers |
| Triage | Auto-advance per action | On for trash and move | All computers |
| Projects | Default canvas, image duration, gap, fit | 16:9, 5 s, —, cover | All computers |
| Export | Local export folder, Drive export folder | Asks each time; Triptych Exports | Local: this computer; Drive: all |
| Sources | Local folders: add, remove (restarts the container) | None | This computer |
| Layout | Sidebar and hotbar shown | Both shown | This computer |
| Search | Default scope | Whole library | All computers |

- Changing the local sync directory moves the encrypted blobs to the new location in the background, with progress and cancel.
- Turning local sync off turns synced files into cached files, evicted as space is needed. Nothing on Drive changes.

## Architecture and data model

Triptych is a Python (FastAPI) server plus a TypeScript web UI, run in Docker. The encrypted catalog in `~/Triptych` holds file details, tags, settings and history, and Pillow and ffmpeg handle rendering.

```mermaid
flowchart LR
  B["Browser UI<br/>TypeScript + React"] <-->|HTTP| API
  subgraph Server["Local server (FastAPI, in Docker)"]
    API["HTTP API<br/>tags, queries, projects, media streaming"]
    IDX["Indexer + watcher"]
    TH["Thumbnailer<br/>thumbs, video reels, proxies"]
    AP["Auto-placer"]
    EX["Export renderer<br/>PNG, JPEG, PDF, MP4"]
    DS["Drive sync<br/>changes feed, local sync, offline queue"]
  end
  Server -- files --> LF["Local folders<br/>rename, move, trash"]
  Server -- writes --> TD["~/Triptych<br/>catalog.db (encrypted), thumbnails, vault.json<br/>+ blob store"]
  Server -- calls --> FF["ffmpeg + Pillow"]
  DS <-->|syncs| GD["Google Drive<br/>files, tags, projects"]
```

The browser only ever talks to the local server. The server reads local media where it sits, syncs file actions, tags and projects with Drive, and keeps its own data, encrypted, in `~/Triptych` and the blob store.

**Stack**

| Layer | Choice | Why |
| --- | --- | --- |
| Server | Python 3.12, FastAPI, uvicorn | Mature media libraries; small local server. |
| UI | TypeScript, React, Vite, TanStack Virtual | Virtualized grid for 50k+ items; drag-and-drop editor. |
| Database | SQLite in WAL mode, FTS5 for name search | One file; fast indexed queries; SQLCipher encrypts it. |
| Images | Pillow + pillow-heif | Thumbnails, HEIC support, image and PDF export. |
| Video | ffmpeg / ffprobe | Metadata, posters, proxies; MP4 export through the xstack filter. |
| File watching | watchdog | File change events on every OS. |
| Google Drive | google-api-python-client, google-auth-oauthlib | Official Drive v3 client; desktop OAuth flow with a loopback redirect. |
| Local trash | Send2Trash | Moves files from .triptych/trash/ to the OS trash on every platform. |
| Encryption | sqlcipher3, cryptography (AES-256-GCM), argon2-cffi | Encrypted catalog, chunked encrypted blobs, passphrase-derived key. |

The player and the exporter compute panel rectangles from the same layout JSON (fractions of the canvas). That shared geometry is what makes exports match playback.

**Storage layout**

```
~/Triptych/                  /data inside the container
  catalog.db                 encrypted: details, tags, settings, history, sign-in token
  vault.json                 format version and passphrase salt
  thumbs/                    encrypted thumbnails, reels and previews
<blob store>/                set in Settings, e.g. /mnt/d/Triptych/vault on Windows
  00/ … ff/                  encrypted synced and cached Drive files
<local folder>/.triptych/
  tags.db                    that folder's tags, encrypted with its own salt
  trash/                     trashed local files until the app quits
```

**Data model**

| Table | Key fields |
| --- | --- |
| media | id, source (local or drive), drive\_file\_id, sync\_state (cloud, cached, pinned), important, important\_effective, important\_reason, rel\_path, content\_hash, type, ext, width, height, aspect, duration\_ms, size\_bytes, mtime, taken\_at, camera, status |
| tag | id, group\_id, name, color, pinned\_slot, implies\_important |
| media\_tag | media\_id, tag\_id |
| saved\_view | id, name, sort, filter\_rule |
| layout | id, name, is\_preset, panels (rectangles as canvas fractions) |
| project | id, name, canvas\_w, canvas\_h, bg\_color, gap\_px, margin\_px, default\_fit, image\_duration\_ms, drive\_file\_id, updated\_at |
| slide | id, project\_id, position, layout\_id, duration\_override\_ms |
| panel | slide\_id, index, media\_id, fit, focal\_x, focal\_y, in\_ms, out\_ms, end\_behavior, unmuted, locked, rule, pick\_order |
| export\_job | id, project\_id, format, settings, status, progress, output\_path |
| action\_log | id, batch\_id, media\_id, action (rename, move, copy, trash, tag, importance, extract, upload, project edit), before, after, at, undone |
| sync\_queue | id, drive\_file\_id, op, payload, attempts, status, created\_at |
| drive\_state | account\_email, changes\_page\_token, pinned\_folder\_ids, cache\_limit\_bytes |
| archive\_entry | archive\_media\_id, entry\_path, size, compressed\_size, header\_offset, crc32, extracted\_drive\_file\_id |
| tag\_group | id, parent\_id, name, color, exclusive, implies\_important, position |
| folder | id, source, drive\_folder\_id, parent\_id, rel\_path, important |
| warm\_state | media\_id, thumb\_ready, reel\_ready, preview\_ready, protected, checked\_at |
| local\_folder | id, path, read\_only, tags\_location (folder or central) |
| media\_fts | Full-text index of name and folder path, used by search |

Every sortable column on `media` gets an index, and `media_tag` is indexed both ways. That keeps sort and filter queries fast past 50,000 rows.

## Non-functional requirements

| Area | Requirement |
| --- | --- |
| Performance | First grid page in under 1 s on any library size; full index of 50,000 files in under 10 min on a recent laptop; sort/filter queries under 200 ms; 60 fps grid scrolling; a cached hover preview within 150 ms; unlock to home view in under 2 s. |
| Safety of media | Triptych never edits file contents. File operations (rename, move, copy, new folder, upload, extract, trash) happen only on request and are undoable. Drive deletions go to Drive's trash; local deletions reach the OS trash only after the session. |
| Privacy | Server binds to 127.0.0.1 only and needs a per-session token in the URL. The only network calls go to Google's APIs, and only after you connect a Drive account. |
| Portability | Runs on macOS and on Windows through WSL 2 from the same Docker image. Paths in each folder's `.triptych/` are relative to the folder, so a copied folder opens with its tags intact. |
| Resilience | Indexing can be interrupted and resumes where it stopped. Corrupt or unreadable files are listed as errors, not crashes. |
| Install | Runs in Docker, which is the only install requirement; the image bundles ffmpeg and every library. |
| Confidentiality at rest | With the vault on, no file name, type, thumbnail or content is readable on disk while Triptych is closed or locked. Runs on macOS and Windows (WSL 2) with the same image. |

## Development workflow

You never run Docker commands by hand. The launcher works out what changed and does the rebuild, restart or migration itself, and development runs against separate data so a feature branch can never damage your real library.

**Two modes**

| Command | Data | Drive | Code changes |
| --- | --- | --- | --- |
| `./triptych` | Your real data in `~/Triptych` | Your real My Drive | Uses the built image; meant for the main branch |
| `./triptych dev` | Separate data per worktree in `~/Triptych-dev/<worktree>` | The fake Drive with a fixture library | Source is mounted into the container and reloads live |
| `./triptych dev --drive` | Same as dev | Your real Drive, limited to one test folder set in dev settings | Same as dev |

Both modes can run at once: normal on port 8010, each dev instance on the next free port. A second normal instance on the same data refuses to start.

**What happens for each kind of change**

| Change | What happens | What you do |
| --- | --- | --- |
| UI code (TypeScript, CSS) | Dev: the open tab updates in place within a second. Normal: the image rebuilds on next launch. | Nothing in dev |
| Server code (Python) | Dev: the server restarts in 1–2 s and the dev vault unlocks itself; the open tab reconnects. | Nothing |
| Dependencies or Dockerfile | The launcher fingerprints the Dockerfile and lockfiles; a new fingerprint means it rebuilds the image before starting. Old images are pruned. | Re-run the launcher |
| Catalog schema | Migrations run automatically right after unlock (the catalog is encrypted, so they need the key), after a backup of the catalog. | Nothing |
| Drive data format (projects, app properties) | Versioned and additive: new fields are added, never repurposed, so an older version on your other computer keeps working. A breaking change bumps the major version, and older versions then open read-only. | Nothing |
| Background jobs mid-run | Exports, extracts and uploads are queued in the catalog and resume after the restart. | Nothing |

**Switching branches**

- In dev, just check out the branch. Live reload picks up code; if the fingerprint changed, the launcher says so and rebuilds when you re-run it.
- Each schema version gets its own copy of the dev catalog (copied from the newest older one, then migrated). Switching back to an older branch opens its own copy, so there are no down-migrations to write.
- Agents working in separate git worktrees each run their own dev instance, with their own port and data, side by side.

**Updating your real install**

- `git checkout main`, `git pull`, `./triptych`. The launcher stops the running instance gracefully (finishing in-flight Drive writes), rebuilds only if the fingerprint changed, and starts the new version.
- The open browser tab drops to the unlock screen when the server restarts; after unlocking it loads the new UI, and migrations run before the home view appears.
- Run feature branches on real data only through `./triptych dev --drive` with a test folder, never with plain `./triptych`.

**Launcher commands:** `./triptych`, `./triptych dev [--drive]`, `./triptych stop`, `./triptych rebuild` (force a rebuild), `./triptych reset-dev` (delete this worktree's dev data). Internally the launcher drives Docker Compose.

## Testing and acceptance

Each risky area has an automated check, and each milestone ends with a manual pass of its use cases on macOS and on WSL.

- **Search parser:** table-driven tests of example queries and their expected syntax trees, covering every operator, spacing variants (`tag:rating:1`, `tag : rating : 1`) and malformed input.
- **Nothing readable at rest:** index a fixture library with known file names, lock the vault, then scan `~/Triptych`, the blob store and each `.triptych/` for those names, extensions and image or video file headers. Any hit fails.
- **Export matches playback:** render fixed projects in the browser player and the exporter and compare frames at set times, including the audio hand-off rule.
- **Sync:** a fake Drive API built from recorded responses tests the changes feed, offline queue, rate-limit backoff and conflict rules, including two computers editing at once.
- **Undo:** every action type is applied and undone on a fixture library; the result must equal the starting state.
- **Scale:** a generated catalog of 50,000 files checks the performance targets in the table above.

**When checks run (kept fast for agent-driven development)**

There is no deployment pipeline: Triptych is built locally by the launcher, so there is nothing to deploy. Checks are split into three tiers so the one run after every change stays under 2 minutes.

| Tier | When | What | Time budget |
| --- | --- | --- | --- |
| Check | After every change, by the agent or person making it; also the only CI job on push | Lint (ruff, eslint), type checks (pyright, tsc), unit tests: search parser, undo, sync against the fake Drive, tag and importance rules, on small fixtures | Under 2 minutes on a laptop |
| Full | Before closing a milestone or merging a large change; manual trigger in CI | Docker image build, nothing-readable-at-rest scan, export-versus-playback frames, a browser end-to-end pass of the core flows (Playwright) | Under 10 minutes |
| Release | End of each milestone, by hand | 50,000-file scale test, manual pass on macOS and WSL, smoke test against a real Drive test folder | As long as needed |

Rules that keep it fast:

- Check-tier tests never touch the network, a real Drive, Docker or heavy ffmpeg work. Slow tests carry a marker and are skipped unless asked for.
- One command runs each tier (`make check`, `make full`); agents run `make check` before reporting a change done.
- CI caches dependencies and runs only the Check tier on push, as one job with no OS matrix, since Docker makes macOS and WSL identical.
- A flaky test is fixed or deleted, never retried until it passes.
- If the Check tier passes 2 minutes, the slowest tests move to Full rather than the budget growing.

## Milestones

1. **Library.** Launcher with normal and dev modes and a fixture library, \`make check\`, indexer, encrypted catalog (SQLCipher) with unlock screen, explorer home view with sidebar and toggles, explorer-style selection, local folder sources, Settings page, auto-lock, thumbnails, virtualized grid, focus view, hover previews and reels for local files, sort.
2. **Tags and filters.** Search language and parser, undo and redo for every action, tag management with nested and exclusive groups, importance marks, hotbar and hotkeys, trash, rename, move, bulk tagging, tag-rule filters, the other filters, saved views.
3. **Google Drive.** Fake Drive for tests and dev mode, first-run setup and sign-in, browsing with Drive thumbnails, local sync set up in Settings, two-way sync, tags and projects stored on Drive, offline queue, the warmer and protected cache for important media, encrypted vault for pinned and cached files and thumbnails.
4. **Archives and duplicates.** Duplicates view and cleanup; browse zips by range requests, preview entries, extract to Drive with resume, trash-after-extract prompt.
5. **Projects.** Preset and custom layouts, manual placement, slide timing, browser playback.
6. **Auto-placement.** Per-panel rules, run settings, swap and reshuffle.
7. **Export.** Single image and PDF first, then MP4/WebM through ffmpeg.

Each milestone is usable on its own: after milestone 2, Triptych is already a working triage and tagging tool. Google Drive comes ahead of projects because all of your media will live there.

## Open questions

None open. Local folders stay as sources; a read-only folder keeps its tags in \~/Triptych.
