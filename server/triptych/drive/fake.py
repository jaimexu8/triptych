from __future__ import annotations

import hashlib
import io
import itertools
import threading
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from PIL import Image

from triptych.drive.client import (
    ByteStream,
    ChangesTokenExpiredError,
    DriveError,
    DriveNotFoundError,
    DriveOfflineError,
)
from triptych.drive.model import FOLDER_MIME, Change, ChangesPage, DriveFile, FilesPage
from triptych.media import imaging
from triptych.media.formats import MIME, ext_of

ROOT_ID = "root-folder"
_NO_THUMBNAIL = frozenset({"heic", "heif", "mkv", "avi"})


class FakeDrive:
    """An in-memory My Drive with a changes feed, for tests and dev mode."""

    def __init__(self, *, account: str = "fake@example.com", page_size: int = 1000) -> None:
        self._account = account
        self.page_size = page_size
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._files: dict[str, DriveFile] = {ROOT_ID: DriveFile(ROOT_ID, "My Drive", FOLDER_MIME)}
        self._content: dict[str, bytes] = {}
        self._log: list[str] = []
        self.appdata: dict[str, bytes] = {}
        self._expired_before = 0
        self.offline = False
        self.calls: list[str] = []

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if self.offline:
            raise DriveOfflineError("fake drive is offline")

    def _record(self, file: DriveFile) -> DriveFile:
        self._files[file.id] = file
        self._log.append(file.id)
        return file

    def account(self) -> str:
        return self._account

    def root_id(self) -> str:
        return ROOT_ID

    def start_page_token(self) -> str:
        with self._lock:
            self._call("start_page_token")
            return str(len(self._log))

    def list_files(self, page_token: str | None) -> FilesPage:
        with self._lock:
            self._call("list_files")
            live = sorted((f for f in self._files.values() if not f.trashed and f.id != ROOT_ID), key=lambda f: f.id)
            start = int(page_token or 0)
            chunk = live[start : start + self.page_size]
            more = start + self.page_size < len(live)
            return FilesPage(chunk, str(start + self.page_size) if more else None)

    def changes(self, page_token: str) -> ChangesPage:
        with self._lock:
            self._call("changes")
            start = int(page_token)
            if start < self._expired_before or start > len(self._log):
                raise ChangesTokenExpiredError(page_token)
            pending = self._log[start:]
            chunk = pending[: self.page_size]
            seen: dict[str, Change] = {}
            for file_id in chunk:
                file = self._files.get(file_id)
                seen[file_id] = Change(file_id, file is None, file)
            end = start + len(chunk)
            if end < len(self._log):
                return ChangesPage(list(seen.values()), str(end), None)
            return ChangesPage(list(seen.values()), None, str(end))

    def thumbnail(self, file_id: str) -> bytes | None:
        with self._lock:
            self._call("thumbnail")
            file = self._files.get(file_id)
            if file is None or not file.has_thumbnail:
                return None
            return imaging.thumbnail_from_bytes(self._content[file_id])

    def download(self, file_id: str, start: int, end: int) -> bytes:
        with self._lock:
            self._call("download")
            if file_id not in self._content:
                raise DriveError(f"no content for {file_id}")
            return self._content[file_id][start : end + 1]

    def _live(self, file_id: str) -> DriveFile:
        file = self._files.get(file_id)
        if file is None:
            raise DriveNotFoundError(file_id)
        return file

    def get(self, file_id: str) -> DriveFile:
        with self._lock:
            self._call("get")
            return self._live(file_id)

    def rename(self, file_id: str, name: str) -> DriveFile:
        with self._lock:
            self._call("rename")
            return self._record(replace(self._live(file_id), name=name))

    def move(self, file_id: str, new_parent: str, old_parent: str | None) -> DriveFile:
        with self._lock:
            self._call("move")
            self._live(new_parent)
            return self._record(replace(self._live(file_id), parents=(new_parent,)))

    def set_trashed(self, file_id: str, trashed: bool) -> DriveFile:
        with self._lock:
            self._call("set_trashed")
            return self._record(replace(self._live(file_id), trashed=trashed))

    def list_trashed(self, page_token: str | None) -> FilesPage:
        with self._lock:
            self._call("list_trashed")
            live = sorted((f for f in self._files.values() if f.trashed), key=lambda f: f.id)
            start = int(page_token or 0)
            chunk = live[start : start + self.page_size]
            more = start + self.page_size < len(live)
            return FilesPage(chunk, str(start + self.page_size) if more else None)

    def create_folder(self, name: str, parent: str) -> DriveFile:
        with self._lock:
            self._call("create_folder")
            self._live(parent)
            return self._record(DriveFile(f"folder-{next(self._ids)}", name, FOLDER_MIME, (parent,)))

    def upload(self, name: str, data: bytes, parent: str, app_properties: Mapping[str, str] | None = None) -> DriveFile:
        with self._lock:
            self._call("upload")
            self._live(parent)
        file = self.add_file(name, data, parent)
        if not app_properties:
            return file
        with self._lock:
            return self._record(replace(file, app_properties=dict(app_properties)))

    def find_by_property(self, parent: str, key: str, value: str) -> DriveFile | None:
        with self._lock:
            self._call("find_by_property")
            return next(
                (
                    f
                    for f in self._files.values()
                    if not f.trashed and f.parent == parent and f.app_properties.get(key) == value
                ),
                None,
            )

    def upload_stream(
        self,
        name: str,
        stream: ByteStream,
        size: int,
        parent: str,
        app_properties: Mapping[str, str] | None = None,
    ) -> DriveFile:
        with self._lock:
            self._call("upload")
            self._live(parent)
        data = stream.read()
        if len(data) != size:
            raise DriveError("file changed during upload")
        file = self.add_file(name, data, parent)
        if not app_properties:
            return file
        with self._lock:
            return self._record(replace(file, app_properties=dict(app_properties)))

    def copy(self, file_id: str, parent: str, name: str) -> DriveFile:
        with self._lock:
            self._call("copy")
            source = self._live(file_id)
            self._live(parent)
            copy = replace(source, id=f"file-{next(self._ids)}", name=name, parents=(parent,), trashed=False)
            self._content[copy.id] = self._content[file_id]
            return self._record(copy)

    def set_properties(self, file_id: str, properties: dict[str, str | None]) -> DriveFile:
        with self._lock:
            self._call("set_properties")
            file = self._live(file_id)
            merged = {**file.app_properties}
            for key, value in properties.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            return self._record(replace(file, app_properties=merged))

    def read_appdata(self, name: str) -> bytes | None:
        with self._lock:
            self._call("read_appdata")
            return self.appdata.get(name)

    def write_appdata(self, name: str, data: bytes) -> None:
        with self._lock:
            self._call("write_appdata")
            self.appdata[name] = data

    def list_appdata(self, prefix: str = "") -> list[str]:
        with self._lock:
            self._call("list_appdata")
            return sorted(name for name in self.appdata if name.startswith(prefix))

    def delete_appdata(self, name: str) -> None:
        with self._lock:
            self._call("delete_appdata")
            self.appdata.pop(name, None)

    def add_folder(self, name: str, parent: str = ROOT_ID) -> DriveFile:
        with self._lock:
            return self._record(DriveFile(f"folder-{next(self._ids)}", name, FOLDER_MIME, (parent,)))

    def add_file(
        self, name: str, content: bytes, parent: str = ROOT_ID, *, modified_ms: int = 1_700_000_000_000
    ) -> DriveFile:
        ext = ext_of(name)
        width = height = None
        if MIME.get(ext, "").startswith("image/") and ext not in _NO_THUMBNAIL:
            try:
                with Image.open(io.BytesIO(content)) as img:
                    img.load()
                    width, height = img.size
            except OSError:
                width = height = None
        file = DriveFile(
            f"file-{next(self._ids)}",
            name,
            MIME.get(ext, "application/octet-stream"),
            (parent,),
            size=len(content),
            md5=hashlib.md5(content, usedforsecurity=False).hexdigest(),
            modified_ms=modified_ms,
            width=width,
            height=height,
            has_thumbnail=width is not None,
        )
        with self._lock:
            self._content[file.id] = content
            return self._record(file)

    def update(
        self,
        file_id: str,
        *,
        name: str | None = None,
        parent: str | None = None,
        trashed: bool | None = None,
        app_properties: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> DriveFile:
        with self._lock:
            file = self._files[file_id]
            if content is not None:
                self._content[file_id] = content
                file = replace(file, size=len(content), md5=hashlib.md5(content, usedforsecurity=False).hexdigest())
            if name is not None:
                file = replace(file, name=name)
            if parent is not None:
                file = replace(file, parents=(parent,))
            if trashed is not None:
                file = replace(file, trashed=trashed)
            if app_properties is not None:
                file = replace(file, app_properties=dict(app_properties))
            return self._record(file)

    def delete(self, file_id: str) -> None:
        with self._lock:
            self._files.pop(file_id, None)
            self._content.pop(file_id, None)
            self._log.append(file_id)

    def expire_tokens(self) -> None:
        with self._lock:
            self._expired_before = len(self._log)

    def peek(self, file_id: str) -> DriveFile:
        return self._files[file_id]

    def list_all(self) -> list[DriveFile]:
        with self._lock:
            return list(self._files.values())

    def seed(self, directory: Path) -> None:
        folders = {directory: ROOT_ID}
        for path in sorted(directory.rglob("*")):
            if path.is_symlink() or any(part.startswith(".") for part in path.relative_to(directory).parts):
                continue
            parent = folders[path.parent]
            if path.is_dir():
                folders[path] = self.add_folder(path.name, parent).id
            elif path.is_file():
                self.add_file(path.name, path.read_bytes(), parent)
