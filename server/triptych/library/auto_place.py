from __future__ import annotations

import secrets
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from triptych.catalog.db import Connection, Row, seeded_rank_sql
from triptych.library import projects
from triptych.library.archive_scope import archived_media
from triptych.library.projects import PickOrder, normalize_rule
from triptych.library.search_compiler import compile_query

Scope = Literal["current", "append_n", "append_until_exhausted"]
MAX_APPEND_SLIDES = 50
SEED_LIMIT = 2**31

_ORDER_BY: dict[PickOrder, str] = {
    "name": "m.name_key, m.id",
    "date": "m.taken_sort DESC, m.id",
    "duration": "m.duration_ms DESC, m.id",
}


@dataclass(frozen=True)
class PanelRule:
    rule: str | None
    pick_order: PickOrder = "random"


@dataclass(frozen=True)
class PanelSpec:
    index: int
    rule: str
    pick_order: PickOrder


@dataclass
class AutoPlaceResult:
    project: dict[str, Any]
    warnings: list[str]
    slides_added: int
    seed: int


def new_seed() -> int:
    return secrets.randbelow(SEED_LIMIT)


def candidate_ids(conn: Connection, rule: str, library_filter: str, pick_order: PickOrder, seed: int = 0) -> list[int]:
    terms = [f"({t})" for t in (rule, library_filter) if t]
    where, params = compile_query(" AND ".join(terms), conn) if terms else ("1=1", [])
    if pick_order == "random":
        rank, rank_args = seeded_rank_sql("m.id", seed)
        order, order_args = f"{rank}, m.id", rank_args
    else:
        order, order_args = _ORDER_BY[pick_order], ()
    rows = conn.execute(
        f"""
        SELECT m.id FROM media m
        WHERE m.type = 'image' AND m.status = 'ok' AND NOT {archived_media()} AND ({where})
        ORDER BY {order}
        """,
        [*params, *order_args],
    )
    return [int(r["id"]) for r in rows]


def _first(order: Iterable[int], *excluded: set[int]) -> int | None:
    return next((m for m in order if not any(m in ex for ex in excluded)), None)


@dataclass
class Picker:
    conn: Connection
    seed: int
    library_filter: str = ""
    no_repeats: bool = True
    shared_pools: bool = True
    placed: set[int] = field(default_factory=set[int])
    wrapped: bool = field(default=False, init=False)
    _orders: dict[tuple[str, PickOrder, int], list[int]] = field(
        default_factory=dict[tuple[str, PickOrder, int], list[int]], init=False
    )
    _cycles: dict[str | int, set[int]] = field(default_factory=dict[str | int, set[int]], init=False)

    def order(self, spec: PanelSpec) -> list[int]:
        seed = self.seed if self.shared_pools else self.seed + spec.index
        key = (spec.rule, spec.pick_order, seed if spec.pick_order == "random" else 0)
        if key not in self._orders:
            self._orders[key] = candidate_ids(self.conn, spec.rule, self.library_filter, spec.pick_order, seed)
        return self._orders[key]

    def pick(self, spec: PanelSpec, on_slide: set[int], *, after: int | None = None) -> int | None:
        order = self.order(spec)
        if after is not None and after in order:
            start = order.index(after) + 1
            order = order[start:] + order[:start]
        if self.no_repeats:
            chosen = _first(order, self.placed, on_slide)
            if chosen is not None:
                self.placed.add(chosen)
            return chosen
        pool_key: str | int = spec.rule if self.shared_pools else spec.index
        if pool_key not in self._cycles:
            self._cycles[pool_key] = self.placed & set(order)
        cycle = self._cycles[pool_key]
        blocked = on_slide if self.shared_pools else set[int]()
        chosen = _first(order, cycle, blocked)
        if chosen is None:
            chosen = _first(order, blocked)
            if chosen is not None:
                self.wrapped = True
                cycle.clear()
        if chosen is not None:
            cycle.add(chosen)
        return chosen

    def fill(self, specs: Sequence[PanelSpec], on_slide: set[int] | None = None) -> list[int | None]:
        taken = set(on_slide or ())
        picks: list[int | None] = []
        for spec in specs:
            chosen = self.pick(spec, taken)
            if chosen is not None:
                taken.add(chosen)
            picks.append(chosen)
        return picks


def _spec(row: Row, rule: str | None = None, pick_order: PickOrder | None = None) -> PanelSpec:
    return PanelSpec(
        index=int(row["panel_index"]),
        rule=normalize_rule(rule if rule is not None else row["rule"]),
        pick_order=pick_order or row["pick_order"],
    )


def _no_match(spec: PanelSpec) -> str:
    return f"Panel {spec.index + 1} rule '{spec.rule or 'All'}' matched no available media"


def _is_kept(row: Row, keep_manual_picks: bool) -> bool:
    return bool(row["locked"]) or (keep_manual_picks and bool(row["manual_pick"]))


_SLIDE_PANELS = """
    SELECT id, panel_index, media_id, locked, manual_pick, rule, pick_order
    FROM panel WHERE slide_id = ? ORDER BY panel_index
"""


def preview_auto_place(
    conn: Connection,
    project_id: int,
    slide_id: int,
    *,
    panel_rules: Mapping[int, PanelRule] | None = None,
    library_filter: str | None = None,
    shared_pools: bool = True,
    no_repeats: bool = True,
) -> dict[str, Any]:
    projects.require_slides_project(conn, project_id)
    projects.require_slide(conn, project_id, slide_id)
    rows = conn.execute(_SLIDE_PANELS, (slide_id,)).fetchall()
    overrides = panel_rules or {}
    specs = [
        _spec(r, o.rule or "", o.pick_order) if (o := overrides.get(int(r["panel_index"]))) is not None else _spec(r)
        for r in rows
    ]
    placed = projects.project_media(conn, project_id, exclude_panels=frozenset(int(r["id"]) for r in rows))
    filt = normalize_rule(library_filter)

    matches: dict[str, set[int]] = {}
    panels_per_rule: dict[str, int] = defaultdict(int)
    for spec in specs:
        if spec.rule not in matches:
            matches[spec.rule] = set(candidate_ids(conn, spec.rule, filt, "name"))
        panels_per_rule[spec.rule] += 1
    available = {rule: len(found - placed) for rule, found in matches.items()}

    if not specs:
        max_full_slides = 0
    elif no_repeats or shared_pools:
        max_full_slides = min(available[r] // n for r, n in panels_per_rule.items())
    else:
        max_full_slides = min(available[s.rule] for s in specs)

    return {
        "panel_matches": [
            {
                "panel_index": s.index,
                "rule": s.rule,
                "pick_order": s.pick_order,
                "match_count": len(matches[s.rule]),
                "available_count": available[s.rule],
            }
            for s in specs
        ],
        "max_full_slides": max_full_slides,
        "warnings": [
            f"Panel {s.index + 1} rule '{s.rule or 'All'}' has 0 matching files" for s in specs if not matches[s.rule]
        ],
    }


def auto_place(
    conn: Connection,
    project_id: int,
    slide_id: int,
    *,
    scope: Scope = "current",
    count: int = 1,
    no_repeats: bool = True,
    shared_pools: bool = True,
    keep_manual_picks: bool = True,
    library_filter: str | None = None,
    seed: int | None = None,
    panel_rules: Mapping[int, PanelRule] | None = None,
) -> AutoPlaceResult:
    run_seed = new_seed() if seed is None else seed
    warnings: list[str] = []
    added = 0
    with projects.editing(conn, project_id):
        projects.require_slides_project(conn, project_id)
        base = projects.require_slide(conn, project_id, slide_id)
        if panel_rules:
            conn.executemany(
                "UPDATE panel SET rule = ?, pick_order = ? WHERE slide_id = ? AND panel_index = ?",
                [(normalize_rule(r.rule) or None, r.pick_order, slide_id, idx) for idx, r in panel_rules.items()],
            )
        rows = conn.execute(_SLIDE_PANELS, (slide_id,)).fetchall()
        specs = [_spec(r) for r in rows]
        replaced = [r for r in rows if not _is_kept(r, keep_manual_picks)] if scope == "current" else []
        picker = Picker(
            conn,
            run_seed,
            normalize_rule(library_filter),
            no_repeats,
            shared_pools,
            projects.project_media(conn, project_id, exclude_panels=frozenset(int(r["id"]) for r in replaced)),
        )

        if scope == "current":
            replaced_ids = {int(r["id"]) for r in replaced}
            on_slide = {
                int(r["media_id"]) for r in rows if r["media_id"] is not None and int(r["id"]) not in replaced_ids
            }
            updates: list[tuple[int | None, int]] = []
            for row, spec in zip(rows, specs, strict=True):
                if int(row["id"]) not in replaced_ids:
                    continue
                chosen = picker.pick(spec, on_slide)
                if chosen is None:
                    warnings.append(_no_match(spec))
                else:
                    on_slide.add(chosen)
                updates.append((chosen, int(row["id"])))
            conn.executemany("UPDATE panel SET media_id = ?, manual_pick = 0 WHERE id = ?", updates)
        elif specs:
            limit = count if scope == "append_n" else MAX_APPEND_SLIDES
            for _ in range(limit):
                picker.wrapped = False
                picks = picker.fill(specs)
                if scope == "append_until_exhausted" and (None in picks or picker.wrapped):
                    if added == 0:
                        warnings.extend(_no_match(s) for s, m in zip(specs, picks, strict=True) if m is None)
                    break
                warnings.extend(_no_match(s) for s, m in zip(specs, picks, strict=True) if m is None)
                sid = projects.insert_slide(conn, project_id, str(base["layout_preset"]), base["custom_layout_json"])
                conn.executemany(
                    """
                    UPDATE panel SET rule = ?, pick_order = ?, media_id = ?, manual_pick = 0
                    WHERE slide_id = ? AND panel_index = ?
                    """,
                    [(s.rule or None, s.pick_order, m, sid, s.index) for s, m in zip(specs, picks, strict=True)],
                )
                added += 1
    return AutoPlaceResult(projects.get_project(conn, project_id), list(dict.fromkeys(warnings)), added, run_seed)


def _panels_of_project(conn: Connection, project_id: int, slide_id: int | None = None) -> list[Row]:
    return conn.execute(
        """
        SELECT pa.id, pa.slide_id, pa.panel_index, pa.media_id, pa.locked, pa.manual_pick, pa.rule, pa.pick_order,
               m.status AS media_status
        FROM panel pa
        JOIN slide s ON s.id = pa.slide_id
        LEFT JOIN media m ON m.id = pa.media_id
        WHERE s.project_id = ? AND (? IS NULL OR s.id = ?)
        ORDER BY s.position, pa.panel_index
        """,
        (project_id, slide_id, slide_id),
    ).fetchall()


def _refill(
    conn: Connection, project_id: int, rows: Sequence[Row], targets: set[int], picker: Picker, *, random: bool
) -> tuple[int, list[str]]:
    on_slide: dict[int, set[int]] = defaultdict(set)
    for r in rows:
        if int(r["id"]) not in targets and r["media_id"] is not None:
            on_slide[int(r["slide_id"])].add(int(r["media_id"]))
    picker.placed |= projects.project_media(conn, project_id, exclude_panels=frozenset(targets))
    updates: list[tuple[int | None, int]] = []
    warnings: list[str] = []
    for r in rows:
        if int(r["id"]) not in targets:
            continue
        spec = _spec(r, pick_order="random" if random else None)
        chosen = picker.pick(spec, on_slide[int(r["slide_id"])])
        if chosen is None:
            warnings.append(_no_match(spec))
            continue
        on_slide[int(r["slide_id"])].add(chosen)
        updates.append((chosen, int(r["id"])))
    conn.executemany("UPDATE panel SET media_id = ?, manual_pick = 0 WHERE id = ?", updates)
    return len(updates), list(dict.fromkeys(warnings))


def reshuffle(
    conn: Connection,
    project_id: int,
    slide_id: int | None = None,
    keep_manual_picks: bool = True,
    library_filter: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    with projects.editing(conn, project_id):
        projects.require_slides_project(conn, project_id)
        if slide_id is not None:
            projects.require_slide(conn, project_id, slide_id)
        rows = _panels_of_project(conn, project_id, slide_id)
        targets = {int(r["id"]) for r in rows if not _is_kept(r, keep_manual_picks)}
        conn.executemany("UPDATE panel SET media_id = NULL, manual_pick = 0 WHERE id = ?", [(t,) for t in targets])
        picker = Picker(conn, new_seed(), normalize_rule(library_filter))
        _, warnings = _refill(conn, project_id, rows, targets, picker, random=True)
    return projects.get_project(conn, project_id), warnings


def auto_fill_empty_panels(
    conn: Connection, project_id: int, library_filter: str | None = None
) -> tuple[dict[str, Any], int]:
    with projects.editing(conn, project_id):
        projects.require_slides_project(conn, project_id)
        rows = _panels_of_project(conn, project_id)
        targets = {int(r["id"]) for r in rows if r["media_id"] is None or r["media_status"] == "missing"}
        picker = Picker(conn, new_seed(), normalize_rule(library_filter))
        filled, _ = _refill(conn, project_id, rows, targets, picker, random=False)
    return projects.get_project(conn, project_id), filled


def auto_fill_panel(
    conn: Connection,
    project_id: int,
    panel_id: int,
    rule: str | None = None,
    library_filter: str | None = None,
) -> dict[str, Any]:
    with projects.editing(conn, project_id):
        projects.require_slides_project(conn, project_id)
        row = projects.require_panel(conn, project_id, panel_id)
        if rule is not None:
            conn.execute("UPDATE panel SET rule = ? WHERE id = ?", (normalize_rule(rule) or None, panel_id))
        spec = _spec(row, rule)
        others = {
            int(r["media_id"])
            for r in conn.execute(
                "SELECT media_id FROM panel WHERE slide_id = ? AND id != ? AND media_id IS NOT NULL",
                (row["slide_id"], panel_id),
            )
        }
        placed = projects.project_media(conn, project_id, exclude_panels=frozenset({panel_id}))
        chosen = Picker(conn, new_seed(), normalize_rule(library_filter), placed=placed).pick(spec, others)
        if chosen is not None:
            conn.execute("UPDATE panel SET media_id = ?, manual_pick = 0 WHERE id = ?", (chosen, panel_id))
    return projects.get_project(conn, project_id)


def swap_panel_media(
    conn: Connection, project_id: int, panel_id: int, library_filter: str | None = None
) -> tuple[dict[str, Any], int | None]:
    with projects.editing(conn, project_id):
        projects.require_slides_project(conn, project_id)
        row = projects.require_panel(conn, project_id, panel_id)
        current: int | None = row["media_id"]
        on_slide = {
            int(r["media_id"])
            for r in conn.execute(
                "SELECT media_id FROM panel WHERE slide_id = ? AND media_id IS NOT NULL", (row["slide_id"],)
            )
        }
        picker = Picker(conn, panel_id, normalize_rule(library_filter), no_repeats=False)
        chosen = picker.pick(_spec(row), on_slide, after=current)
        if chosen is not None:
            conn.execute("UPDATE panel SET media_id = ?, manual_pick = 0 WHERE id = ?", (chosen, panel_id))
    return projects.get_project(conn, project_id), chosen
