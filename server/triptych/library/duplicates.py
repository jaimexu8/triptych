from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

from triptych.catalog.db import Connection, transaction
from triptych.library import actions, tags
from triptych.library.actions import generate_batch_id
from triptych.library.archive_scope import archived_media
from triptych.session import Services

log = logging.getLogger(__name__)

BulkRule = Literal["oldest", "newest", "shortest_path", "inside_folder", "most_tags"]


@dataclass(frozen=True)
class DuplicateCopy:
    id: int
    name: str
    path: str
    rel_path: str
    source: str
    mtime: int
    size_bytes: int
    important: bool
    folder_id: int | None
    tags: list[str]


@dataclass(frozen=True)
class DuplicateGroup:
    content_hash: str
    size_bytes: int
    wasted_bytes: int
    sample_media_id: int
    copies: list[DuplicateCopy]


def list_duplicate_groups(conn: Connection) -> list[DuplicateGroup]:
    groups_rows = conn.execute(
        f"""
        SELECT content_hash, size_bytes, count(*) as cnt,
               (size_bytes * (count(*) - 1)) as wasted_bytes,
               min(id) as sample_id
        FROM media m
        WHERE content_hash IS NOT NULL AND status = 'ok' AND NOT {archived_media()}
        GROUP BY content_hash, size_bytes
        HAVING cnt > 1
        ORDER BY wasted_bytes DESC, size_bytes DESC
        """
    ).fetchall()
    if not groups_rows:
        return []

    result: list[DuplicateGroup] = []
    for gr in groups_rows:
        chash = str(gr["content_hash"])
        size = int(gr["size_bytes"])
        wasted = int(gr["wasted_bytes"])
        sample_id = int(gr["sample_id"])

        copies_rows = conn.execute(
            f"""
            SELECT m.id, m.name, m.rel_path, m.source, m.mtime, m.size_bytes,
                   m.important_effective, m.folder_id, lf.host_path
            FROM media m
            LEFT JOIN local_folder lf ON lf.id = m.local_folder_id
            WHERE m.content_hash = ? AND m.size_bytes = ? AND m.status = 'ok' AND NOT {archived_media()}
            ORDER BY m.id ASC
            """,
            (chash, size),
        ).fetchall()

        copies: list[DuplicateCopy] = []
        for cr in copies_rows:
            mid = int(cr["id"])
            tag_rows = conn.execute(
                "SELECT t.name FROM media_tag mt JOIN tag t ON t.id = mt.tag_id WHERE mt.media_id = ? ORDER BY t.name",
                (mid,),
            ).fetchall()
            tag_names = [str(tr["name"]) for tr in tag_rows]
            host_path = cr["host_path"] or ""
            rel = cr["rel_path"] or cr["name"]
            full_path = f"{host_path}/{rel}".lstrip("/") if host_path else str(rel)

            copies.append(
                DuplicateCopy(
                    id=mid,
                    name=str(cr["name"]),
                    path=full_path,
                    rel_path=str(cr["rel_path"] or cr["name"]),
                    source=str(cr["source"]),
                    mtime=int(cr["mtime"] or 0),
                    size_bytes=int(cr["size_bytes"]),
                    important=bool(cr["important_effective"]),
                    folder_id=cr["folder_id"],
                    tags=tag_names,
                )
            )

        if len(copies) > 1:
            result.append(
                DuplicateGroup(
                    content_hash=chash,
                    size_bytes=size,
                    wasted_bytes=wasted,
                    sample_media_id=sample_id,
                    copies=copies,
                )
            )
    return result


def resolve_duplicate_group(
    services: Services,
    keep_id: int,
    trash_ids: list[int],
    *,
    batch_id: str | None = None,
) -> str:
    with services.edits:
        bid = batch_id or generate_batch_id()
        conn = services.catalog.conn()

        # Merge tags from all trash_ids to keep_id
        all_ids = [keep_id, *trash_ids]
        placeholders = ",".join("?" for _ in all_ids)
        distinct_tags = [
            int(r[0])
            for r in conn.execute(
                f"SELECT DISTINCT tag_id FROM media_tag WHERE media_id IN ({placeholders})", tuple(all_ids)
            ).fetchall()
        ]
        current_tags = {
            int(r[0]) for r in conn.execute("SELECT tag_id FROM media_tag WHERE media_id = ?", (keep_id,)).fetchall()
        }
        missing_tags = [tid for tid in distinct_tags if tid not in current_tags]
        if missing_tags:
            before_tags = sorted(current_tags)
            after_tags = sorted(current_tags | set(missing_tags))
            tags.assign_tags(conn, [keep_id], missing_tags, services.folder_stores)
            with transaction(conn):
                actions.log_action(
                    conn,
                    bid,
                    "tag",
                    keep_id,
                    None,
                    before={"media_id": keep_id, "tag_ids": before_tags},
                    after={"media_id": keep_id, "tag_ids": after_tags},
                )

        # Merge importance: if any trash copy was important, mark keep_id important
        any_important = bool(
            conn.execute(
                f"SELECT 1 FROM media WHERE id IN ({placeholders}) AND important_effective = 1 LIMIT 1",
                tuple(all_ids),
            ).fetchone()
        )
        keep_important = bool(
            conn.execute("SELECT important FROM media WHERE id = ?", (keep_id,)).fetchone()["important"]
        )
        if any_important and not keep_important:
            actions.set_importance(services, "media", [keep_id], True)

        # Trash the other copies
        actions.trash_items(services, trash_ids, [], batch_id=bid)
        return bid


def pick_keeper(
    copies: list[DuplicateCopy],
    rule: BulkRule,
    preferred_folder_id: int | None = None,
) -> DuplicateCopy:
    if rule == "oldest":
        return min(copies, key=lambda c: (c.mtime, c.id))
    if rule == "newest":
        return max(copies, key=lambda c: (c.mtime, -c.id))
    if rule == "shortest_path":
        return min(copies, key=lambda c: (len(c.path), c.mtime, c.id))
    if rule == "most_tags":
        return max(copies, key=lambda c: (len(c.tags), -c.mtime, -c.id))
    if rule == "inside_folder" and preferred_folder_id is not None:
        inside = [c for c in copies if c.folder_id == preferred_folder_id]
        if inside:
            return min(inside, key=lambda c: (c.mtime, c.id))
        return min(copies, key=lambda c: (c.mtime, c.id))
    return min(copies, key=lambda c: (c.mtime, c.id))


def bulk_resolve(
    services: Services,
    rule: BulkRule,
    *,
    group_hashes: list[str] | None = None,
    preferred_folder_id: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        all_groups = list_duplicate_groups(conn)
        if group_hashes is not None:
            hashes_set = set(group_hashes)
            groups = [g for g in all_groups if g.content_hash in hashes_set]
        else:
            groups = all_groups

        plan: list[dict[str, Any]] = []
        total_freed = 0
        total_trashed_count = 0

        for g in groups:
            keeper = pick_keeper(g.copies, rule, preferred_folder_id)
            trash_copies = [c for c in g.copies if c.id != keeper.id]
            trash_ids = [c.id for c in trash_copies]
            freed = sum(c.size_bytes for c in trash_copies)
            total_freed += freed
            total_trashed_count += len(trash_ids)
            plan.append(
                {
                    "content_hash": g.content_hash,
                    "keep": keeper.id,
                    "trash": trash_ids,
                    "freed_bytes": freed,
                }
            )

        if dry_run:
            return {
                "dry_run": True,
                "groups_count": len(plan),
                "trashed_count": total_trashed_count,
                "freed_bytes": total_freed,
                "plan": plan,
            }

        bid = generate_batch_id()
        for p in plan:
            resolve_duplicate_group(services, p["keep"], p["trash"], batch_id=bid)

        return {
            "batch_id": bid,
            "groups_count": len(plan),
            "trashed_count": total_trashed_count,
            "freed_bytes": total_freed,
        }
