# Triptych

Triptych is a private, single-user media library and multi-panel composition tool. It turns your Google Drive and local folders of images and videos into one tagged, searchable library, and lets you build slides from it: three photos side by side, a photo-video-photo strip, a 2x2 grid. It runs a server on your machine and opens in the browser. Nothing is sent anywhere except your own Google Drive.

Everything Triptych stores is encrypted with SQLCipher and AES-GCM, and unlocked only in memory with your passphrase. While Triptych is closed or locked, nothing readable remains on disk.

## Features

**Library and triage**

- Browse Google Drive and local folders in one grid or list, with thumbnails and hover video reels. Triptych opens on Google Drive when it's connected, and on All files otherwise. Spinners and placeholder shapes show while folders, previews, and files load. Folders and zips with at least four images or videos show a 2x2 mosaic of evenly spaced contents, and hovering shows a larger preview. `Ctrl`/`Cmd` `+` and `-` change the thumbnail size (`0` resets it).
- A large media viewer with its controls in a bar above the media, an optional, collapsible strip of thumbnails for the other files in the folder (`S`), and an option to show the previous and next files beside the current one, at the same size, when their shapes leave room (`N`). The next few files in the direction you're moving are loaded in the background and kept in memory, so stepping through a folder shows them without waiting.
- Triage with one key per action: tag, mark Favorite (`F`; ★ shown next to the name in the grid and list), rename, move, trash. Every hotkey can be rebound in Settings; press `?` for the cheat sheet. The hotbar holds the actions on the selection and hides and reappears from its own place at the bottom of the window (`H`). Auto-advance after an action is toggled from the status bar (`A`).
- Upload images, videos, and zips with the Upload button, or drop them from your computer onto the file view (into the folder you're in) or onto a folder (into that folder). Uploads to Google Drive show up at once and reach Drive in the background. An existing file is never overwritten (the upload is named `name copy`), and each upload can be undone.
- Download the selection to your computer with Download on the hotbar, the right-click menu, or `D`. One file downloads as itself; several files or folders download as one zip that keeps the folder structure, streamed as it's built. Files that live only on Google Drive are fetched as part of the download.
- Cut, copy, paste, drag and drop onto folders, batch rename with patterns (default `file_{n}`; `{name}`, `{ext}`, `{date}`, and padded counters like `{n:03}` are available), and a right-click menu.
- Full undo and redo for every action, from the top bar or the keyboard, listed in the History panel until you quit.
- Folder and view changes go into browser history, so back/forward and trackpad swipes work.

**Tags, search, and saved views**

- Nested tag groups, exclusive groups (one tag per group), custom colors, and pinned tags 1–9 on the hotbar.
- Tag folders the same way as files. A folder's tags show in the viewer and the list view, are stored on Drive for Drive folders, and `tag:` searches also find the files inside a tagged folder.
- Mark files, folders, and zips as Favorites directly, through a tag, a parent folder, or a saved view. Favorite folders and zips are listed in the Favorites section alongside files. Everything inside a favorite folder, including subfolders and files added later (such as extracted zips), shows the star too.
- A search language with `AND`, `OR`, `NOT`, grouping, and filters such as `tag:beach -tag:blurry`, `type:video duration:<30s`, `size:>10MB`, `is:favorite`, and `is:untagged`. A filter panel builds queries visually.
- Save any query and sort order as a named view in the sidebar.

**Google Drive**

- Browse and search all of My Drive without downloading it. Files can stay cloud-only, download when you open them, or be kept as encrypted local copies.
- Local Sync in Settings chooses what to keep on disk: nothing extra, selected favorites and tags (Archive optional), or everything. Downloads run in the background with a live progress line in the terminal, favorites and smaller files first, and can continue while Triptych is locked.
- Encrypted copies live in a vault folder (default `~/Triptych/vault`). Point that at a large drive with `./triptych blob-dir set <path>`; the path must sit inside a mount root.
- Renames, moves, tags, favorites, and uploads sync back to Drive in the background and work offline until Drive is reachable. Uploads run several at a time over reused connections, and anything still waiting resumes the next time you unlock Triptych.
- Tags and projects are stored on Drive, so every computer sees the same library.

**Import from links**

- Paste links to posts on the sites you configure, and the photos and videos in each post are saved to a folder of its own in Google Drive. On a gallery site, a link to a profile saves everything the profile lists. Videos are saved at the best quality offered, files already in the library are skipped, and importing a post again adds only what's missing. Imported files are recognized before downloading, even after they're renamed or moved. Set the destination in Settings.
- Off until you set it up: copy `.env.example` to `.env`, fill in each site's address and the names its pages use, then restart Triptych. A site with no address is off. The two token settings are only for sites whose file list needs a token from the page. `TRIPTYCH_IMPORT_GALLERY_DELAY` is the number of seconds between pages from the gallery site (15 if blank), and `TRIPTYCH_IMPORT_GALLERY_FILE_DELAY` between files from its other addresses (1 if blank). If the site says requests come too fast, the import pauses, then carries on more slowly. An import cut off by locking or a restart continues after the next unlock. `.env` is never committed.

**Archive**

- Archive files or folders from anywhere (`Shift+A`) into a top-level `Archive` folder in Google Drive. Local items are uploaded and the originals moved to Triptych's trash; both are undoable. The Archive is always in the sidebar and says so when nothing has been archived yet.
- Archived items stay out of All files, Recent, Favorites, search, Duplicates, and background preview generation. Inside the Archive, a file's preview loads only when you select, hover, or open it, unless the whole Drive is kept offline.

**Zip files and duplicates**

- Open a zip as a read-only folder, view entries without extracting, extract one entry, or extract several zips at once.
- Extraction runs in the background with progress in the status bar. The new folder appears at once and fills in as files are extracted, and finished files can be used while the rest extract. A zip whose contents sit inside one top-level folder extracts straight into a folder named after the zip, without the extra level.
- Zips on Google Drive extract on your computer: each file is saved to the encrypted local cache and shows up right away, then uploads to Drive in the background (the status bar shows how many are waiting). Files waiting to upload are never evicted from the cache, and an upload cut off by quitting or a network drop resumes without making a duplicate.
- Extract + archive (`Shift+E`) extracts zips and then moves them to the Drive Archive.
- Find exact duplicates across local folders and Drive, and clean them up.

**Projects and export**

- Build slides from layouts of panels, by hand or automatically from tag rules that fill panels until matches run out. Rotate, flip, zoom, and set the focal point of each panel or track; playback and exports show the same framing. Double-click a panel or a file in the editor's library drawer to preview it, with video playback, in a large window.
- Play projects fullscreen in the browser, or export them as MP4, a PDF with one page per slide, or a single PNG or JPEG.
- The Projects page lists past exports with their status, a download link, and Show in library, which opens the folder holding the file when it's on Drive or in a library folder.

**Privacy and safety**

- The catalog, caches, and logs are encrypted at rest and unlocked by a passphrase (Argon2id key derivation). The vault unlocks as soon as the correct passphrase is typed and locks automatically when idle or when you press `L`.
- File operations use descriptor-based traversal (`O_NOFOLLOW`, `fstat`) to block symlink and path-traversal attacks.
- Triptych runs in a Docker container as an unprivileged user and can see only the parent folders you mount (your Downloads folder by default).

## Tech stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, SQLCipher, `cryptography` (Argon2id and AES-GCM), FFmpeg/PyAV for probing, thumbnails, proxies, and export.
- **Frontend**: React 19, TypeScript, Vite, plain CSS.
- **Runtime**: Docker Compose.
- **Tests**: pytest, Vitest, and Playwright.

## Getting started

### Requirements

- macOS or Linux (including WSL2)
- Docker Desktop, or Docker Engine with Compose
- Python 3.12 with [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+

### Running Triptych

```bash
./triptych                          # start on your real data in ~/Triptych
./triptych stop                     # stop it
./triptych rebuild                  # rebuild the image, then start
./triptych mount-root list          # show the parent folders Triptych can see
./triptych mount-root add <path>    # let Triptych see another folder (e.g. an external drive)
./triptych blob-dir                 # show where encrypted Drive copies are stored
./triptych blob-dir set <path>      # move that vault (must be inside a mount root)
```

Triptych opens at `http://127.0.0.1:8010`, or at the next free port if something else is using 8010; the launcher prints the address it chose.

### Running Triptych as a server for your other devices

One always-on machine can hold the library while your other computers use it from the browser. The server does all the work (extracting, archiving, exporting, previews); the other devices store nothing.

```bash
./triptych serve --origin https://triptych.example.com   # first run: remember the address devices use
./triptych serve                                          # later runs, and after pulling updates
./triptych setup-code                                     # the code the first device needs to create the passphrase
./triptych stop serve
```

- The server listens only on `127.0.0.1:8010`. Put an HTTPS proxy in front of it; `docker/proxy` has a Caddy setup that serves the address over a private network such as Tailscale, with a Let's Encrypt certificate from the DNS challenge (see `docs/central-server.md`).
- The container restarts by itself after a crash or reboot, and starts locked. Unlock it from any device.
- The passphrase belongs to the server. Every browser signs in with it, even while another device has the server unlocked. Locking from any device, or no input from any device for the auto-lock time, locks the server and signs out every browser.
- Jobs started from one device show in the status bar on every device, with the device that started them. An extraction cut off by locking continues after the next unlock.
- Quit is replaced by Lock, and Settings has Empty trash.

Local folders added in Settings must sit inside a mount root. Folders must be real paths, not symbolic links. The blob directory holds encrypted local copies of Google Drive files and must sit inside a mount root too (for example `/mnt/d/Triptych/vault` on WSL).

### Development

```bash
./triptych dev            # dev instance with the fixture library and a fake Drive (passphrase: triptych-dev)
./triptych dev --drive    # dev instance against real Google Drive
./triptych stop dev       # stop the dev instance
./triptych reset-dev      # delete this worktree's dev data

make check                # ruff, pyright, eslint, tsc, pytest, vitest (under 2 minutes)
make e2e                  # Playwright browser tests (uses your installed Google Chrome)
make full                 # check + production build + browser tests + slow media tests + Docker image
uv run pytest -q tests/test_at_rest.py   # verify nothing readable is left on disk
```

> [!NOTE]
> During development, always use `./triptych dev`. Plain `./triptych` runs against your personal data in `~/Triptych`.

## Repository layout

```
server/triptych/   FastAPI app: catalog, vault, library actions, Drive sync, media processing
web/               React frontend and Playwright tests (web/e2e)
tests/             Python tests
docker/            Dev container entrypoint
docs/PRD.md        Product requirements and design notes
triptych           Launcher script
```
