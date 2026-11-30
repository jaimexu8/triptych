from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.library import projects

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
