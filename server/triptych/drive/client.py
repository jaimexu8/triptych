from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from triptych.drive.model import ChangesPage, DriveFile, FilesPage


class DriveError(Exception):
    pass


class DriveOfflineError(DriveError):
    pass


class DriveRateLimitedError(DriveError):
    pass


class DriveUnavailableError(DriveError):
    pass


class DriveFullError(DriveError):
    pass


class DriveSignInError(DriveError):
    pass


class ChangesTokenExpiredError(DriveError):
    pass


class DriveNotFoundError(DriveError):
    pass


RETRYABLE: tuple[type[DriveError], ...] = (DriveOfflineError, DriveRateLimitedError, DriveUnavailableError)
BLOCKED: tuple[type[DriveError], ...] = (DriveSignInError, DriveFullError)


class ByteStream(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...

    def seek(self, offset: int, whence: int = 0, /) -> int: ...


class DriveClient(Protocol):
    def account(self) -> str: ...

    def root_id(self) -> str: ...

    def start_page_token(self) -> str: ...

    def list_files(self, page_token: str | None) -> FilesPage: ...

    def changes(self, page_token: str) -> ChangesPage: ...

    def thumbnail(self, file_id: str) -> bytes | None: ...

    def download(self, file_id: str, start: int, end: int) -> bytes: ...

    def get(self, file_id: str) -> DriveFile: ...

    def rename(self, file_id: str, name: str) -> DriveFile: ...

    def move(self, file_id: str, new_parent: str, old_parent: str | None) -> DriveFile: ...

    def set_trashed(self, file_id: str, trashed: bool) -> DriveFile: ...

    def list_trashed(self, page_token: str | None) -> FilesPage: ...

    def delete(self, file_id: str) -> None: ...

    def create_folder(self, name: str, parent: str) -> DriveFile: ...

    def upload(
        self, name: str, data: bytes, parent: str, app_properties: Mapping[str, str] | None = None
    ) -> DriveFile: ...

    def find_by_property(self, parent: str, key: str, value: str) -> DriveFile | None: ...

    def upload_stream(
        self,
        name: str,
        stream: ByteStream,
        size: int,
        parent: str,
        app_properties: Mapping[str, str] | None = None,
    ) -> DriveFile: ...

    def copy(self, file_id: str, parent: str, name: str) -> DriveFile: ...

    def set_properties(self, file_id: str, properties: dict[str, str | None]) -> DriveFile: ...

    def read_appdata(self, name: str) -> bytes | None: ...

    def write_appdata(self, name: str, data: bytes) -> None: ...

    def list_appdata(self, prefix: str = "") -> list[str]: ...

    def delete_appdata(self, name: str) -> None: ...
