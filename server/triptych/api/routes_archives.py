from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.api.http import bytes_response, range_response
from triptych.library import archives, browse
from triptych.library.archives import ZipBombError, ZipPasswordError
from triptych.media.formats import MIME, ext_of

router = APIRouter(prefix="/api/zip", dependencies=[RequireUnlocked])


@router.get("/{media_id}/preview")
def zip_preview(media_id: int, services: ServicesDep) -> dict[str, Any]:
    try:
        zf, _ = archives.open_zip_archive(services, media_id)
        with zf:
            info = archives.inspect_zip(zf)
            return {
                "counts": info["counts"],
                "total": info["total"],
                "total_bytes": info["total_bytes"],
                "samples": info["samples"],
            }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Archive not found") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot inspect archive: {exc}") from exc


@router.get("/{media_id}/browse")
def zip_browse(media_id: int, services: ServicesDep) -> dict[str, Any]:
    try:
        zf, row = archives.open_zip_archive(services, media_id)
        with zf:
            info = archives.inspect_zip(zf)
            crumbs = browse.breadcrumb(services.catalog.conn(), row["folder_id"]) if row["folder_id"] else []
            return {
                "media_id": media_id,
                "name": row["name"],
                "folder_id": row["folder_id"],
                "breadcrumb": crumbs,
                "counts": info["counts"],
                "total": info["total"],
                "total_bytes": info["total_bytes"],
                "entries": info["entries"],
            }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Archive not found") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot browse archive: {exc}") from exc


@router.get("/{media_id}/entry/thumb")
def zip_entry_thumb(
    media_id: int,
    request: Request,
    services: ServicesDep,
    entry: str = Query(...),
    password: str | None = Query(None),
) -> Response:
    try:
        zf, _ = archives.open_zip_archive(services, media_id)
        with zf:
            data = archives.read_zip_entry(zf, entry, password=password)
            thumb_data = archives.render_zip_entry_thumbnail(data)
            return bytes_response(request, thumb_data, "image/jpeg")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Entry not found") from exc
    except ZipPasswordError as exc:
        raise HTTPException(status_code=401, detail="Password required") from exc
    except ZipBombError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot render thumbnail: {exc}") from exc


@router.get("/{media_id}/entry/raw")
def zip_entry_raw(
    media_id: int,
    request: Request,
    services: ServicesDep,
    entry: str = Query(...),
    password: str | None = Query(None),
) -> Response:
    try:
        zf, _ = archives.open_zip_archive(services, media_id)
        with zf:
            data = archives.read_zip_entry(zf, entry, password=password)
            ext = ext_of(entry)
            mime = MIME.get(ext, "application/octet-stream")

            def body(start: int, end: int) -> Iterator[bytes]:
                yield data[start : end + 1]

            return range_response(request, len(data), mime, body)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Entry not found") from exc
    except ZipPasswordError as exc:
        raise HTTPException(status_code=401, detail="Password required") from exc
    except ZipBombError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot read entry: {exc}") from exc


class ExtractBody(BaseModel):
    target_folder_id: int | None = None
    media_only: bool = True
    password: str | None = None


@router.post("/{media_id}/extract")
def extract_archive(
    media_id: int,
    body: ExtractBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    try:
        res = archives.extract_archive(
            services,
            media_id,
            target_folder_id=body.target_folder_id,
            media_only=body.media_only,
            password=body.password,
        )
        st.bump()
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Archive not found") from exc
    except ZipPasswordError as exc:
        raise HTTPException(status_code=401, detail="Password required") from exc
    except ZipBombError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Extraction failed: {exc}") from exc


class ExtractEntryBody(BaseModel):
    entry: str
    password: str | None = None


@router.post("/{media_id}/extract-entry")
def extract_archive_entry(
    media_id: int,
    body: ExtractEntryBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    try:
        res = archives.extract_single_entry(services, media_id, body.entry, password=body.password)
        st.bump()
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Entry not found") from exc
    except ZipPasswordError as exc:
        raise HTTPException(status_code=401, detail="Password required") from exc
    except ZipBombError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Extraction failed: {exc}") from exc
