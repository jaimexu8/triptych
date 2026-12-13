from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from triptych.library import actions
from triptych.library.exporter import open_media_stream
from triptych.media import pdf

if TYPE_CHECKING:
    from triptych.session import Services


def page_name(stem: str, number: int, count: int) -> str:
    return f"{stem} {number:0{len(str(count))}d}.png"


def read_pdf(services: Services, media_id: int) -> bytes:
    with open_media_stream(services, media_id) as src:
        return src.read()


def pages_to_images(
    services: Services,
    media_id: int,
    *,
    batch_id: str,
    advance: Callable[[int], None] = lambda _: None,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    row = services.catalog.conn().execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None or row["type"] != "pdf":
        raise ValueError("not a pdf")
    if row["folder_id"] is None:
        raise ValueError("the pdf is not in a folder yet")
    data = read_pdf(services, media_id)
    count = pdf.page_count(data)
    stem = PurePosixPath(str(row["name"])).stem
    with services.edits:
        folder_name = actions.free_folder_name(services, int(row["folder_id"]), stem)
        folder_id = int(actions.create_folder(services, int(row["folder_id"]), folder_name, batch_id)["folder_id"])
    made = 0
    for index in range(count):
        if is_cancelled():
            break
        image = pdf.page_png(data, index)
        name = page_name(stem, index + 1, count)
        actions.upload_file(services, folder_id, name, image, mtime=int(row["mtime"]), batch_id=batch_id)
        made += 1
        advance(1)
    return {"media_id": media_id, "folder_name": folder_name, "pages": made}
