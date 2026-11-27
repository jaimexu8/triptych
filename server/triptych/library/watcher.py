from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path

from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
    FileClosedEvent,
    FileClosedNoWriteEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileOpenedEvent,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver, ObservedWatch

from triptych.library.indexer import PathEvent

log = logging.getLogger(__name__)


def _relative(root: Path, raw: str | bytes) -> str | None:
    path = os.fsdecode(raw)
    try:
        rel = Path(path).relative_to(root)
    except ValueError:
        return None
    parts = rel.parts
    if not parts or any(p.startswith(".") for p in parts):
        return None
    return "/".join(parts)


def translate(lf_id: int, root: Path, event: FileSystemEvent) -> PathEvent | None:
    if isinstance(event, FileOpenedEvent | FileClosedNoWriteEvent | DirModifiedEvent):
        return None
    src = _relative(root, event.src_path)
    if isinstance(event, FileMovedEvent | DirMovedEvent):
        dest = _relative(root, event.dest_path)
        is_dir = isinstance(event, DirMovedEvent)
        if src is None and dest is None:
            return None
        if src is None and dest is not None:
            return PathEvent(lf_id, "created", dest, is_dir)
        if dest is None and src is not None:
            return PathEvent(lf_id, "deleted", src, is_dir)
        if src is not None and dest is not None:
            return PathEvent(lf_id, "moved", src, is_dir, dest)
        return None
    if src is None:
        return None
    if isinstance(event, FileCreatedEvent):
        return PathEvent(lf_id, "created", src, False)
    if isinstance(event, DirCreatedEvent):
        return PathEvent(lf_id, "created", src, True)
    if isinstance(event, FileDeletedEvent):
        return PathEvent(lf_id, "deleted", src, False)
    if isinstance(event, DirDeletedEvent):
        return PathEvent(lf_id, "deleted", src, True)
    if isinstance(event, FileModifiedEvent | FileClosedEvent):
        return PathEvent(lf_id, "modified", src, False)
    return None


class _Handler(FileSystemEventHandler):
    def __init__(self, lf_id: int, root: Path, post: Callable[[PathEvent], None]) -> None:
        self._lf_id = lf_id
        self._root = root
        self._post = post

    def on_any_event(self, event: FileSystemEvent) -> None:
        translated = translate(self._lf_id, self._root, event)
        if translated is not None:
            self._post(translated)


class Watcher:
    def __init__(self, roots: dict[int, Path], post: Callable[[PathEvent], None]) -> None:
        self._observer: BaseObserver = Observer()
        self._post = post
        self._watches: dict[int, ObservedWatch] = {}
        for lf_id, root in roots.items():
            self.watch(lf_id, root)

    def watch(self, lf_id: int, root: Path) -> None:
        try:
            self._watches[lf_id] = self._observer.schedule(
                _Handler(lf_id, root.resolve(), self._post), str(root), recursive=True
            )
        except OSError as exc:
            log.warning("cannot watch a local folder: %s", type(exc).__name__)

    def unwatch(self, lf_id: int) -> None:
        watch = self._watches.pop(lf_id, None)
        if watch is not None:
            self._observer.unschedule(watch)

    def start(self) -> None:
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=10)
