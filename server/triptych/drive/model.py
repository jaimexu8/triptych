from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from triptych.media.formats import MediaType, classify

FOLDER_MIME = "application/vnd.google-apps.folder"

_EMPTY: Mapping[str, str] = MappingProxyType({})


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime_type: str
    parents: tuple[str, ...] = ()
    size: int = 0
    md5: str | None = None
    modified_ms: int = 0
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    taken_ms: int | None = None
    camera: str | None = None
    has_thumbnail: bool = False
    trashed: bool = False
    app_properties: Mapping[str, str] = field(default=_EMPTY)

    @property
    def is_folder(self) -> bool:
        return self.mime_type == FOLDER_MIME

    @property
    def parent(self) -> str | None:
        return self.parents[0] if self.parents else None

    @property
    def media_type(self) -> MediaType | None:
        by_name = classify(self.name)
        if by_name is not None:
            return by_name
        if self.mime_type.startswith("image/"):
            return "image"
        if self.mime_type.startswith("video/"):
            return "video"
        return None


@dataclass(frozen=True)
class Change:
    file_id: str
    removed: bool
    file: DriveFile | None


@dataclass(frozen=True)
class FilesPage:
    files: list[DriveFile]
    next_page_token: str | None


@dataclass(frozen=True)
class ChangesPage:
    changes: list[Change]
    next_page_token: str | None
    new_start_page_token: str | None
