from __future__ import annotations

from typing import Protocol

from triptych.drive.model import ChangesPage, FilesPage


class DriveError(Exception):
    pass


class DriveOfflineError(DriveError):
    pass


class DriveRateLimitedError(DriveError):
    pass


class ChangesTokenExpiredError(DriveError):
    pass


class DriveClient(Protocol):
    def account(self) -> str: ...

    def root_id(self) -> str: ...

    def start_page_token(self) -> str: ...

    def list_files(self, page_token: str | None) -> FilesPage: ...

    def changes(self, page_token: str) -> ChangesPage: ...

    def thumbnail(self, file_id: str) -> bytes | None: ...

    def download(self, file_id: str, start: int, end: int) -> bytes: ...
