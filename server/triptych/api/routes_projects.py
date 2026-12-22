from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.api.http import NO_STORE
from triptych.config import OutsideMountError
from triptych.drive.client import DriveError, DriveNotFoundError
from triptych.library import actions, auto_place, exporter, projects
from triptych.library.projects import MAX_ZOOM, MIN_ZOOM, Fit, LayoutPreset, PickOrder, ProjectKind, Rect, Rotation

router = APIRouter(prefix="/api/projects", dependencies=[RequireUnlocked])

_EDGE_TOLERANCE = 1e-6

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
CanvasSide = Annotated[int, Field(ge=16, le=8192)]
Spacing = Annotated[int, Field(ge=0, le=1000)]
Seconds = Annotated[float, Field(gt=0, le=3600)]
Crossfade = Annotated[float, Field(ge=0, le=1)]
Unit = Annotated[float, Field(ge=0, le=1)]
RuleText = Annotated[str, StringConstraints(max_length=2000)]
Id = Annotated[int, Field(ge=1)]
MediaIds = Annotated[list[Id], Field(max_length=10_000)]


class RectBody(BaseModel):
    x: Unit
    y: Unit
    w: Annotated[float, Field(gt=0, le=1)]
    h: Annotated[float, Field(gt=0, le=1)]

    @model_validator(mode="after")
    def _inside_canvas(self) -> Self:
        if self.x + self.w > 1 + _EDGE_TOLERANCE or self.y + self.h > 1 + _EDGE_TOLERANCE:
            raise ValueError("panel extends past the canvas")
        return self

    def rect(self) -> Rect:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}


CustomLayout = Annotated[list[RectBody], Field(min_length=1, max_length=16)]


def _rects(layout: list[RectBody] | None) -> list[Rect] | None:
    return [r.rect() for r in layout] if layout is not None else None


class LayoutBody(BaseModel):
    layout_preset: LayoutPreset | None = None
    custom_layout: CustomLayout | None = None

    @model_validator(mode="after")
    def _custom_needs_rects(self) -> Self:
        if self.layout_preset == "custom" and self.custom_layout is None:
            raise ValueError("custom layout_preset requires custom_layout")
        return self


class CreateProjectBody(BaseModel):
    name: Name
    kind: ProjectKind = "video"
    width: CanvasSide = 1920
    height: CanvasSide = 1080
    bg_color: Color = "#000000"
    gap: Spacing = 8
    margin: Spacing = 16
    default_fit: Fit = "cover"
    default_image_duration: Seconds = 5.0
    crossfade: Crossfade = 0.0


class UpdateProjectBody(BaseModel):
    name: Name | None = None
    width: CanvasSide | None = None
    height: CanvasSide | None = None
    bg_color: Color | None = None
    gap: Spacing | None = None
    margin: Spacing | None = None
    default_fit: Fit | None = None
    default_image_duration: Seconds | None = None
    crossfade: Crossfade | None = None


class DuplicateProjectBody(BaseModel):
    name: Name | None = None


class AddSlideBody(LayoutBody):
    layout_preset: LayoutPreset | None = "row-3"
    position: Annotated[int, Field(ge=0)] | None = None


class ChangeSlideBody(LayoutBody):
    duration_override: Seconds | None = None


class ReorderSlidesBody(BaseModel):
    slide_ids: Annotated[list[Id], Field(min_length=1)]


class UpdatePanelBody(BaseModel):
    media_id: Id | None = None
    clear_media: bool = False
    fit: Fit | None = None
    focal_x: Unit | None = None
    focal_y: Unit | None = None
    rotation: Rotation | None = None
    mirror: bool | None = None
    zoom: Annotated[float, Field(ge=MIN_ZOOM, le=MAX_ZOOM)] | None = None
    in_point: Annotated[float, Field(ge=0)] | None = None
    out_point: Annotated[float, Field(ge=0)] | None = None
    loop: bool | None = None
    unmuted: bool | None = None
    locked: bool | None = None
    rule: RuleText | None = None
    pick_order: PickOrder | None = None
    manual_pick: bool | None = None


class PanelRuleBody(BaseModel):
    rule: RuleText | None = None
    pick_order: PickOrder = "random"


PanelRules = dict[Annotated[int, Field(ge=0)], PanelRuleBody]


def _panel_rules(rules: PanelRules | None) -> dict[int, auto_place.PanelRule] | None:
    if rules is None:
        return None
    return {idx: auto_place.PanelRule(r.rule, r.pick_order) for idx, r in rules.items()}


class AutoPlacePreviewBody(BaseModel):
    slide_id: Id
    panel_rules: PanelRules | None = None
    library_filter: RuleText | None = None
    shared_pools: bool = True
    no_repeats: bool = True


class AutoPlaceBody(BaseModel):
    slide_id: Id
    scope: Literal["current", "append_n", "append_until_exhausted"] = "current"
    count: Annotated[int, Field(ge=1, le=auto_place.MAX_APPEND_SLIDES)] = 1
    no_repeats: bool = True
    shared_pools: bool = True
    keep_manual_picks: bool = True
    library_filter: RuleText | None = None
    seed: Annotated[int, Field(ge=0, lt=auto_place.SEED_LIMIT)] | None = None
    panel_rules: PanelRules | None = None


class ReshuffleBody(BaseModel):
    slide_id: Id | None = None
    keep_manual_picks: bool = True
    library_filter: RuleText | None = None


class SwapPanelBody(BaseModel):
    library_filter: RuleText | None = None


class AutoFillPanelBody(BaseModel):
    rule: RuleText | None = None
    library_filter: RuleText | None = None


class AutoFillEmptyBody(BaseModel):
    library_filter: RuleText | None = None


class FillSlideBody(BaseModel):
    media_ids: MediaIds


class AddMediaBody(BaseModel):
    media_ids: MediaIds


class AddClipsBody(BaseModel):
    panel_id: Id
    media_ids: Annotated[list[Id], Field(min_length=1, max_length=1000)]
    position: Annotated[int, Field(ge=0)] | None = None


class UpdateClipBody(BaseModel):
    in_point: Annotated[float, Field(ge=0)] | None = None
    out_point: Annotated[float, Field(ge=0)] | None = None
    duration: Annotated[float, Field(gt=0, le=3600)] | None = None
    muted: bool | None = None


class MoveClipBody(BaseModel):
    panel_id: Id
    position: Annotated[int, Field(ge=0)]


class SplitClipBody(BaseModel):
    at: Annotated[float, Field(gt=0)]


class SaveCustomLayoutBody(BaseModel):
    name: Name
    panels: CustomLayout


class StartExportBody(BaseModel):
    format: str
    settings: dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_projects_endpoint(services: ServicesDep) -> list[dict[str, Any]]:
    return projects.list_projects(services.catalog.conn())


@router.post("")
def create_project_endpoint(body: CreateProjectBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.create_project(services.catalog.conn(), **body.model_dump())


@router.get("/exports")
def list_exports_endpoint(services: ServicesDep) -> list[dict[str, Any]]:
    return exporter.list_export_jobs(services)


@router.get("/layouts/custom")
def list_custom_layouts_endpoint(services: ServicesDep) -> list[dict[str, Any]]:
    return projects.list_custom_layouts(services.catalog.conn())


@router.post("/layouts/custom")
def save_custom_layout_endpoint(body: SaveCustomLayoutBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.save_custom_layout(services.catalog.conn(), body.name, [r.rect() for r in body.panels])


@router.get("/{project_id}")
def get_project_endpoint(project_id: int, services: ServicesDep) -> dict[str, Any]:
    return projects.get_project(services.catalog.conn(), project_id)


@router.patch("/{project_id}")
def update_project_endpoint(project_id: int, body: UpdateProjectBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.update_project_settings(
            services.catalog.conn(), project_id, body.model_dump(exclude_unset=True, exclude_none=True)
        )


@router.post("/{project_id}/duplicate")
def duplicate_project_endpoint(project_id: int, body: DuplicateProjectBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.duplicate_project(services.catalog.conn(), project_id, body.name)


@router.delete("/{project_id}")
def delete_project_endpoint(project_id: int, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        batch_id = projects.delete_project(services.catalog.conn(), project_id)
    return {"deleted": True, "id": project_id, "batch_id": batch_id}


@router.post("/{project_id}/slides")
def add_slide_endpoint(project_id: int, body: AddSlideBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.add_slide(
            services.catalog.conn(),
            project_id,
            layout_preset=body.layout_preset or "row-3",
            custom_layout=_rects(body.custom_layout),
            position=body.position,
        )


@router.post("/{project_id}/slides/{slide_id}/duplicate")
def duplicate_slide_endpoint(project_id: int, slide_id: int, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.duplicate_slide(services.catalog.conn(), project_id, slide_id)


@router.delete("/{project_id}/slides/{slide_id}")
def delete_slide_endpoint(project_id: int, slide_id: int, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.delete_slide(services.catalog.conn(), project_id, slide_id)


@router.post("/{project_id}/slides/reorder")
def reorder_slides_endpoint(project_id: int, body: ReorderSlidesBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        try:
            return projects.reorder_slides(services.catalog.conn(), project_id, body.slide_ids)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{project_id}/slides/{slide_id}")
def change_slide_endpoint(
    project_id: int, slide_id: int, body: ChangeSlideBody, services: ServicesDep
) -> dict[str, Any]:
    conn = services.catalog.conn()
    with services.edits:
        try:
            projects.require_slide(conn, project_id, slide_id)
            if body.layout_preset is not None:
                projects.change_slide_layout(conn, project_id, slide_id, body.layout_preset, _rects(body.custom_layout))
            if "duration_override" in body.model_fields_set:
                projects.update_slide_duration(conn, project_id, slide_id, body.duration_override)
            return projects.get_project(conn, project_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{project_id}/panels/{panel_id}")
def update_panel_endpoint(
    project_id: int, panel_id: int, body: UpdatePanelBody, services: ServicesDep
) -> dict[str, Any]:
    updates = body.model_dump(exclude_unset=True)
    if updates.pop("clear_media", False):
        updates["media_id"] = None
    with services.edits:
        return projects.update_panel(services.catalog.conn(), project_id, panel_id, updates)


@router.post("/{project_id}/slides/{slide_id}/fill")
def fill_slide_endpoint(project_id: int, slide_id: int, body: FillSlideBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.fill_slide(services.catalog.conn(), project_id, slide_id, body.media_ids)


@router.post("/{project_id}/add-media")
def add_media_to_project_endpoint(project_id: int, body: AddMediaBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.add_to_open_project(services.catalog.conn(), project_id, body.media_ids)


@router.delete("/{project_id}/tray/{tray_id}")
def remove_from_tray_endpoint(project_id: int, tray_id: int, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.remove_from_tray(services.catalog.conn(), project_id, tray_id)


@router.post("/{project_id}/clips")
def add_clips_endpoint(project_id: int, body: AddClipsBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.add_clips(services.catalog.conn(), project_id, body.panel_id, body.media_ids, body.position)


@router.patch("/{project_id}/clips/{clip_id}")
def update_clip_endpoint(project_id: int, clip_id: int, body: UpdateClipBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.update_clip(services.catalog.conn(), project_id, clip_id, body.model_dump(exclude_unset=True))


@router.post("/{project_id}/clips/{clip_id}/move")
def move_clip_endpoint(project_id: int, clip_id: int, body: MoveClipBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.move_clip(services.catalog.conn(), project_id, clip_id, body.panel_id, body.position)


@router.post("/{project_id}/clips/{clip_id}/split")
def split_clip_endpoint(project_id: int, clip_id: int, body: SplitClipBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.split_clip(services.catalog.conn(), project_id, clip_id, body.at)


@router.delete("/{project_id}/clips/{clip_id}")
def delete_clip_endpoint(project_id: int, clip_id: int, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        return projects.delete_clip(services.catalog.conn(), project_id, clip_id)


@router.post("/{project_id}/undo")
def undo_project_endpoint(project_id: int, services: ServicesDep) -> dict[str, Any]:
    result = actions.undo_project(services, project_id)
    return {"result": result, "project": projects.get_project(services.catalog.conn(), project_id)}


@router.post("/{project_id}/redo")
def redo_project_endpoint(project_id: int, services: ServicesDep) -> dict[str, Any]:
    result = actions.redo_project(services, project_id)
    return {"result": result, "project": projects.get_project(services.catalog.conn(), project_id)}


@router.post("/{project_id}/auto-place/preview")
def auto_place_preview_endpoint(project_id: int, body: AutoPlacePreviewBody, services: ServicesDep) -> dict[str, Any]:
    return auto_place.preview_auto_place(
        services.catalog.conn(),
        project_id,
        body.slide_id,
        panel_rules=_panel_rules(body.panel_rules),
        library_filter=body.library_filter,
        shared_pools=body.shared_pools,
        no_repeats=body.no_repeats,
    )


@router.post("/{project_id}/auto-place")
def auto_place_endpoint(project_id: int, body: AutoPlaceBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        result = auto_place.auto_place(
            services.catalog.conn(),
            project_id,
            body.slide_id,
            scope=body.scope,
            count=body.count,
            no_repeats=body.no_repeats,
            shared_pools=body.shared_pools,
            keep_manual_picks=body.keep_manual_picks,
            library_filter=body.library_filter,
            seed=body.seed,
            panel_rules=_panel_rules(body.panel_rules),
        )
    return {
        "project": result.project,
        "warnings": result.warnings,
        "slides_added": result.slides_added,
        "seed": result.seed,
    }


@router.post("/{project_id}/panels/{panel_id}/swap")
def swap_panel_endpoint(project_id: int, panel_id: int, body: SwapPanelBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        proj, next_mid = auto_place.swap_panel_media(
            services.catalog.conn(), project_id, panel_id, library_filter=body.library_filter
        )
    return {"project": proj, "swapped_media_id": next_mid}


@router.post("/{project_id}/reshuffle")
def reshuffle_endpoint(project_id: int, body: ReshuffleBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        proj, warnings = auto_place.reshuffle(
            services.catalog.conn(),
            project_id,
            slide_id=body.slide_id,
            keep_manual_picks=body.keep_manual_picks,
            library_filter=body.library_filter,
        )
    return {"project": proj, "warnings": warnings}


@router.post("/{project_id}/panels/{panel_id}/auto-fill")
def auto_fill_panel_endpoint(
    project_id: int, panel_id: int, body: AutoFillPanelBody, services: ServicesDep
) -> dict[str, Any]:
    with services.edits:
        proj = auto_place.auto_fill_panel(
            services.catalog.conn(), project_id, panel_id, rule=body.rule, library_filter=body.library_filter
        )
    return {"project": proj}


@router.post("/{project_id}/auto-fill-empty")
def auto_fill_empty_endpoint(project_id: int, body: AutoFillEmptyBody, services: ServicesDep) -> dict[str, Any]:
    with services.edits:
        proj, filled = auto_place.auto_fill_empty_panels(
            services.catalog.conn(), project_id, library_filter=body.library_filter
        )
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
    st: StateDep,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        projects.get_project(conn, project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        exporter.resolve_export_destination(services, body.settings, exporter.exports_dir(services), st.config)
    except (exporter.ExportError, ValueError, OutsideMountError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    job = exporter.create_export_job(conn, project_id, body.format, body.settings)
    exporter.submit_export_job(services, int(job["id"]), st.config)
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


@router.post("/exports/{job_id}/dismiss")
def dismiss_export_job_endpoint(job_id: int, services: ServicesDep) -> dict[str, Any]:
    try:
        exporter.dismiss_export_job(services.catalog.conn(), job_id)
    except exporter.ExportStillRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"dismissed": True, "id": job_id}


_EXPORT_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".zip": "application/zip",
}


@router.get("/exports/{job_id}/download")
def download_export_endpoint(
    job_id: int,
    services: ServicesDep,
) -> Response:
    conn = services.catalog.conn()
    try:
        job = exporter.get_export_job(conn, job_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if job["status"] != "completed" or not job["output_path"]:
        raise HTTPException(status_code=400, detail="Export is not ready for download")

    output_path = str(job["output_path"])
    drive_ref = exporter.parse_drive_output_path(output_path)
    if drive_ref is not None:
        drive_file_id, filename = drive_ref
        if services.drive is None or services.drive_reader is None:
            raise HTTPException(status_code=404, detail="Google Drive is not connected")
        try:
            meta = services.drive.get(drive_file_id)
        except DriveNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Exported file missing on Drive") from exc
        except DriveError as exc:
            raise HTTPException(status_code=503, detail="Google Drive can't be reached") from exc
        media_type = _EXPORT_MIME_TYPES.get(Path(filename).suffix.lower(), "application/octet-stream")
        safe_name = filename.replace('"', "_")
        headers = {**NO_STORE, "Content-Disposition": f'attachment; filename="{safe_name}"'}
        if meta.size <= 0:
            return Response(b"", media_type=media_type, headers=headers)
        stream = services.drive_reader.read(drive_file_id, 0, meta.size - 1)
        return StreamingResponse(stream, media_type=media_type, headers=headers)

    out_file = Path(output_path)
    if not out_file.exists():
        raise HTTPException(status_code=404, detail="Exported file missing on disk")

    media_type = _EXPORT_MIME_TYPES.get(out_file.suffix.lower(), "application/octet-stream")
    return FileResponse(out_file, media_type=media_type, filename=out_file.name)
