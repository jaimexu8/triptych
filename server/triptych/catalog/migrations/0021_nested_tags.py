from __future__ import annotations

from triptych.catalog.db import Connection


def _cols(conn: Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}


def _assignment_count(conn: Connection, tag_id: int) -> int:
    media = int(conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0])
    folder = int(conn.execute("SELECT count(*) FROM folder_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0])
    return media + folder


def _ancestor_names(conn: Connection, parent_id: int | None) -> list[str]:
    names: list[str] = []
    cur = parent_id
    while cur is not None:
        row = conn.execute("SELECT name, parent_id FROM tag WHERE id = ?", (cur,)).fetchone()
        if row is None:
            break
        names.append(str(row["name"]))
        cur = row["parent_id"]
    return names


def _unique_rename(conn: Connection, tag_id: int, name: str, parent_id: int | None) -> str:
    ancestors = _ancestor_names(conn, parent_id)
    for depth in range(1, len(ancestors) + 1):
        # ancestors is [parent, grandparent, ...]; take depth and reverse for path order
        prefix = list(reversed(ancestors[:depth]))
        candidate = " ".join([*prefix, name])
        clash = conn.execute(
            "SELECT 1 FROM tag WHERE lower(name) = lower(?) AND id != ?",
            (candidate, tag_id),
        ).fetchone()
        if clash is None:
            return candidate
    base = " ".join([*reversed(ancestors), name]) if ancestors else name
    candidate = f"{base} {tag_id}"
    while conn.execute(
        "SELECT 1 FROM tag WHERE lower(name) = lower(?) AND id != ?",
        (candidate, tag_id),
    ).fetchone():
        candidate = f"{candidate}_{tag_id}"
    return candidate


def _resolve_name_collisions(conn: Connection) -> None:
    while True:
        collisions = conn.execute(
            "SELECT lower(name) AS n FROM tag GROUP BY lower(name) HAVING count(*) > 1"
        ).fetchall()
        if not collisions:
            break
        for row in collisions:
            rivals = conn.execute(
                "SELECT id, name, parent_id FROM tag WHERE lower(name) = ? ORDER BY id",
                (row["n"],),
            ).fetchall()
            ranked = sorted(
                rivals,
                key=lambda r: (-_assignment_count(conn, int(r["id"])), int(r["id"])),
            )
            for loser in ranked[1:]:
                new = _unique_rename(conn, int(loser["id"]), str(loser["name"]), loser["parent_id"])
                conn.execute("UPDATE tag SET name = ? WHERE id = ?", (new, int(loser["id"])))


def apply(conn: Connection) -> None:
    cols = _cols(conn, "tag")
    if "parent_id" not in cols:
        conn.execute("ALTER TABLE tag ADD COLUMN parent_id INTEGER")
    if "exclusive" not in cols:
        conn.execute("ALTER TABLE tag ADD COLUMN exclusive INTEGER NOT NULL DEFAULT 0")
    if "position" not in cols:
        conn.execute("ALTER TABLE tag ADD COLUMN position INTEGER NOT NULL DEFAULT 0")

    has_groups = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tag_group'").fetchone()
    group_map: dict[int, int] = {}
    if has_groups:
        remaining = [
            dict(r)
            for r in conn.execute(
                "SELECT id, parent_id, name, color, exclusive, implies_important, position, uid, published "
                "FROM tag_group ORDER BY id"
            ).fetchall()
        ]
        placed: set[int] = set()
        while remaining:
            progress = False
            for g in list(remaining):
                parent_old = g["parent_id"]
                if parent_old is not None and int(parent_old) not in placed:
                    continue
                parent_new = group_map.get(int(parent_old)) if parent_old is not None else None
                cur = conn.execute(
                    "INSERT INTO tag (uid, name, parent_id, color, exclusive, implies_important, "
                    "position, published) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        g["uid"],
                        g["name"],
                        parent_new,
                        g["color"],
                        int(g["exclusive"] or 0),
                        int(g["implies_important"] or 0),
                        int(g["position"] or 0),
                        int(g["published"] or 0),
                    ),
                )
                new_id = int(cur.lastrowid or 0)
                group_map[int(g["id"])] = new_id
                placed.add(int(g["id"]))
                remaining.remove(g)
                progress = True
            if not progress:
                for g in remaining:
                    cur = conn.execute(
                        "INSERT INTO tag (uid, name, parent_id, color, exclusive, implies_important, "
                        "position, published) VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
                        (
                            g["uid"],
                            g["name"],
                            g["color"],
                            int(g["exclusive"] or 0),
                            int(g["implies_important"] or 0),
                            int(g["position"] or 0),
                            int(g["published"] or 0),
                        ),
                    )
                    group_map[int(g["id"])] = int(cur.lastrowid or 0)
                break

        if "group_id" in _cols(conn, "tag"):
            for row in conn.execute("SELECT id, group_id FROM tag WHERE group_id IS NOT NULL").fetchall():
                mapped = group_map.get(int(row["group_id"]))
                if mapped is not None:
                    conn.execute("UPDATE tag SET parent_id = ? WHERE id = ?", (mapped, int(row["id"])))

    _resolve_name_collisions(conn)

    # Rebuild tag without group_id. Clear assignment tables first so ON DELETE CASCADE
    # from DROP TABLE tag does not lose them (foreign_keys cannot be toggled mid-transaction).
    conn.execute("CREATE TABLE media_tag_bak AS SELECT * FROM media_tag")
    conn.execute("CREATE TABLE folder_tag_bak AS SELECT * FROM folder_tag")
    conn.execute("DELETE FROM media_tag")
    conn.execute("DELETE FROM folder_tag")
    conn.execute(
        """
        CREATE TABLE tag_nested (
            id INTEGER PRIMARY KEY,
            parent_id INTEGER REFERENCES tag_nested (id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            color TEXT,
            exclusive INTEGER NOT NULL DEFAULT 0,
            implies_important INTEGER NOT NULL DEFAULT 0,
            pinned_slot INTEGER UNIQUE CHECK (pinned_slot BETWEEN 1 AND 9),
            position INTEGER NOT NULL DEFAULT 0,
            uid TEXT,
            published INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        INSERT INTO tag_nested (
            id, parent_id, name, color, exclusive, implies_important, pinned_slot, position, uid, published
        )
        SELECT id, parent_id, name, color, exclusive, implies_important, pinned_slot, position, uid, published
        FROM tag
        """
    )
    conn.execute("DROP TABLE tag")
    conn.execute("ALTER TABLE tag_nested RENAME TO tag")
    conn.execute("CREATE UNIQUE INDEX tag_name_ci ON tag (lower(name))")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS tag_uid ON tag (uid)")
    conn.execute("INSERT INTO media_tag SELECT * FROM media_tag_bak")
    conn.execute("INSERT INTO folder_tag SELECT * FROM folder_tag_bak")
    conn.execute("DROP TABLE media_tag_bak")
    conn.execute("DROP TABLE folder_tag_bak")
    if has_groups:
        conn.execute("DROP TABLE IF EXISTS tag_group")
