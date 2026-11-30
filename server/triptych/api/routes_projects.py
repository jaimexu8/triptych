from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.jobs import Priority
from triptych.library import exporter, projects

router = APIRouter(prefix="/api/projects", dependencies=[RequireUnlocked])


class CreateProjectBody(BaseModel):
    name: str = Field(..., min_length=1)
    width: int = 1920
    height: int = 1080
    bg_color: str = "#000000"
    gap: int = 8
    margin: int = 16
    default_fit: str = "cover"
    default_image_duration: float = 5.0
    crossfade: float = 0.0


class UpdateProjectBody(BaseModel):
    name: str | None = None
    width: int | None = None
    height: int | None = None
    bg_color: str | None = None
    gap: int | None = None
    margin: int | None = None
    default_fit: str | None = None
    default_image_duration: float | None = None
    crossfade: float | None = None


class DuplicateProjectBody(BaseModel):
    name: str | None = None


class AddSlideBody(BaseModel):
    layout_preset: str = "row-3"
    custom_layout: list[dict[str, float]] | None = None
    position: int | None = None


class ChangeSlideLayoutBody(BaseModel):
    layout_preset: str | None = None
    custom_layout: list[dict[str, float]] | None = None
    duration_override: float | None = None


class ReorderSlidesBody(BaseModel):
    slide_ids: list[int]


class UpdatePanelBody(BaseModel):
    media_id: int | None = None
    clear_media: bool = False
    fit: str | None = None
    focal_x: float | None = None
    focal_y: float | None = None
    in_point: float | None = None
    out_point: float | None = None
    loop: bool | None = None
    unmuted: bool | None = None
    locked: bool | None = None
    rule: str | None = None
    pick_order: str | None = None
    manual_pick: bool | None = None


class AutoPlacePreviewBody(BaseModel):
    slide_id: int
    panel_rules: dict[int, dict[str, Any]] | None = None
    library_filter: str | None = None
    shared_pools: bool = True
    no_repeats: bool = True


class AutoPlaceBody(BaseModel):
    slide_id: int
    scope: str = "current"  # "current" | "append_n" | "append_until_exhausted"
    count: int = 1
    no_repeats: bool = True
    shared_pools: bool = True
    keep_manual_picks: bool = True
    library_filter: str | None = None
    seed: int | None = None
    panel_rules: dict[int, dict[str, Any]] | None = None


class ReshuffleBody(BaseModel):
    slide_id: int | None = None
    keep_manual_picks: bool = True
    library_filter: str | None = None


class SwapPanelBody(BaseModel):
    library_filter: str | None = None


class AutoFillPanelBody(BaseModel):
    rule: str | None = None
    library_filter: str | None = None


class AutoFillEmptyBody(BaseModel):
    library_filter: str | None = None


class FillSlideBody(BaseModel):
    media_ids: list[int]


class AddMediaBody(BaseModel):
    media_ids: list[int]


class SaveCustomLayoutBody(BaseModel):
    name: str = Field(..., min_length=1)
    panels: list[dict[str, float]]


class StartExportBody(BaseModel):
    format: str
    settings: dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_projects_endpoint(services: ServicesDep) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    return projects.list_projects(conn)


@router.post("")
def create_project_endpoint(body: CreateProjectBody, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.create_project(
            conn,
            name=body.name,
            width=body.width,
            height=body.height,
            bg_color=body.bg_color,
            gap=body.gap,
            margin=body.margin,
            default_fit=body.default_fit,
            default_image_duration=body.default_image_duration,
            crossfade=body.crossfade,
        )
        st.bump()
        return proj


@router.get("/layouts/custom")
def list_custom_layouts_endpoint(services: ServicesDep) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    return projects.list_custom_layouts(conn)


@router.post("/layouts/custom")
def save_custom_layout_endpoint(body: SaveCustomLayoutBody, services: ServicesDep) -> dict[str, Any]:
    conn = services.catalog.conn()
    return projects.save_custom_layout(conn, body.name, body.panels)


@router.get("/{project_id}")
def get_project_endpoint(project_id: int, services: ServicesDep) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        return projects.get_project(conn, project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found") from exc


@router.patch("/{project_id}")
def update_project_endpoint(
    project_id: int,
    body: UpdateProjectBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        updates = body.model_dump(exclude_unset=True)
        try:
            proj = projects.update_project_settings(conn, project_id, updates)
            st.bump()
            return proj
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Project not found") from exc


@router.post("/{project_id}/duplicate")
def duplicate_project_endpoint(
    project_id: int,
    body: DuplicateProjectBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj = projects.duplicate_project(conn, project_id, body.name)
            st.bump()
            return proj
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Project not found") from exc


@router.delete("/{project_id}")
def delete_project_endpoint(project_id: int, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        projects.delete_project(conn, project_id)
        st.bump()
        return {"deleted": True, "id": project_id}


@router.post("/{project_id}/slides")
def add_slide_endpoint(
    project_id: int,
    body: AddSlideBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj = projects.add_slide(
                conn,
                project_id,
                layout_preset=body.layout_preset,
                custom_layout=body.custom_layout,
                position=body.position,
            )
            st.bump()
            return proj
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Project not found") from exc


@router.post("/{project_id}/slides/{slide_id}/duplicate")
def duplicate_slide_endpoint(
    project_id: int,
    slide_id: int,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj = projects.duplicate_slide(conn, project_id, slide_id)
            st.bump()
            return proj
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{project_id}/slides/{slide_id}")
def delete_slide_endpoint(
    project_id: int,
    slide_id: int,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj = projects.delete_slide(conn, project_id, slide_id)
            st.bump()
            return proj
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/slides/reorder")
def reorder_slides_endpoint(
    project_id: int,
    body: ReorderSlidesBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.reorder_slides(conn, project_id, body.slide_ids)
        st.bump()
        return proj


@router.patch("/{project_id}/slides/{slide_id}")
def change_slide_layout_endpoint(
    project_id: int,
    slide_id: int,
    body: ChangeSlideLayoutBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        if body.layout_preset is not None:
            projects.change_slide_layout(
                conn,
                project_id,
                slide_id,
                body.layout_preset,
                body.custom_layout,
            )
        if "duration_override" in body.model_fields_set:
            projects.update_slide_duration(conn, project_id, slide_id, body.duration_override)
        proj = projects.get_project(conn, project_id)
        st.bump()
        return proj


@router.patch("/{project_id}/panels/{panel_id}")
def update_panel_endpoint(
    project_id: int,
    panel_id: int,
    body: UpdatePanelBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        updates = body.model_dump(exclude_unset=True)
        if updates.pop("clear_media", False):
            updates["media_id"] = None
        proj = projects.update_panel(conn, project_id, panel_id, updates)
        st.bump()
        return proj


@router.post("/{project_id}/slides/{slide_id}/fill")
def fill_slide_endpoint(
    project_id: int,
    slide_id: int,
    body: FillSlideBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.fill_slide(conn, project_id, slide_id, body.media_ids)
        st.bump()
        return proj


@router.post("/{project_id}/add-media")
def add_media_to_project_endpoint(
    project_id: int,
    body: AddMediaBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.add_to_open_project(conn, project_id, body.media_ids)
        st.bump()
        return proj


@router.delete("/{project_id}/tray/{tray_id}")
def remove_from_tray_endpoint(
    project_id: int,
    tray_id: int,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.remove_from_tray(conn, project_id, tray_id)
        st.bump()
        return proj


@router.post("/{project_id}/auto-place/preview")
def auto_place_preview_endpoint(
    project_id: int,
    body: AutoPlacePreviewBody,
    services: ServicesDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        return projects.preview_auto_place(
            conn,
            project_id,
            body.slide_id,
            panel_rules=body.panel_rules,
            library_filter=body.library_filter,
            shared_pools=body.shared_pools,
            no_repeats=body.no_repeats,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/auto-place")
def auto_place_endpoint(
    project_id: int,
    body: AutoPlaceBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj, warnings, added = projects.auto_place(
                conn,
                project_id,
                body.slide_id,
                scope=body.scope,
                count=body.count,
                no_repeats=body.no_repeats,
                shared_pools=body.shared_pools,
                keep_manual_picks=body.keep_manual_picks,
                library_filter=body.library_filter,
                seed=body.seed,
                panel_rules=body.panel_rules,
            )
            st.bump()
            return {"project": proj, "warnings": warnings, "slides_added": added}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/panels/{panel_id}/swap")
def swap_panel_endpoint(
    project_id: int,
    panel_id: int,
    body: SwapPanelBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj, next_mid = projects.swap_panel_media(
                conn,
                project_id,
                panel_id,
                library_filter=body.library_filter,
            )
            st.bump()
            return {"project": proj, "swapped_media_id": next_mid}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/reshuffle")
def reshuffle_endpoint(
    project_id: int,
    body: ReshuffleBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj = projects.reshuffle_project(
            conn,
            project_id,
            slide_id=body.slide_id,
            keep_manual_picks=body.keep_manual_picks,
            library_filter=body.library_filter,
        )
        st.bump()
        return {"project": proj}


@router.post("/{project_id}/panels/{panel_id}/auto-fill")
def auto_fill_panel_endpoint(
    project_id: int,
    panel_id: int,
    body: AutoFillPanelBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        try:
            proj = projects.auto_fill_panel(
                conn,
                project_id,
                panel_id,
                rule=body.rule,
                library_filter=body.library_filter,
            )
            st.bump()
            return {"project": proj}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/auto-fill-empty")
def auto_fill_empty_endpoint(
    project_id: int,
    body: AutoFillEmptyBody,
    services: ServicesDep,
    st: StateDep,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        proj, filled = projects.auto_fill_empty_panels(
            conn,
            project_id,
            library_filter=body.library_filter,
        )
        st.bump()
        return {"project": proj, "filled_count": filled}


@router.get("/{project_id}/export/formats")
def get_export_formats_endpoint(
    project_id: int,
    services: ServicesDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        proj = projects.get_project(conn, project_id)
        return exporter.suggest_export_formats(proj)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/export")
def start_export_endpoint(
    project_id: int,
    body: StartExportBody,
    services: ServicesDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        projects.get_project(conn, project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    job = exporter.create_export_job(conn, project_id, body.format, body.settings)
    job_id = int(job["id"])
    exports_dir = services.catalog.path.parent / "exports"

    services.work.submit(
        f"export-{job_id}",
        Priority.USER_JOB,
        lambda: exporter.run_export_job(services, job_id, exports_dir),
    )
    return job


@router.get("/exports/{job_id}")
def get_export_job_endpoint(
    job_id: int,
    services: ServicesDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        return exporter.get_export_job(conn, job_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/exports/{job_id}")
def cancel_export_job_endpoint(
    job_id: int,
    services: ServicesDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        return exporter.cancel_export_job(conn, job_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/exports/{job_id}/download")
def download_export_endpoint(
    job_id: int,
    services: ServicesDep,
) -> FileResponse:
    conn = services.catalog.conn()
    try:
        job = exporter.get_export_job(conn, job_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if job["status"] != "completed" or not job["output_path"]:
        raise HTTPException(status_code=400, detail="Export is not ready for download")

    out_file = Path(str(job["output_path"]))
    if not out_file.exists():
        raise HTTPException(status_code=404, detail="Exported file missing on disk")

    ext = out_file.suffix.lower()
    mime_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".pdf": "application/pdf",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".zip": "application/zip",
    }
    media_type = mime_types.get(ext, "application/octet-stream")
    return FileResponse(out_file, media_type=media_type, filename=out_file.name)
