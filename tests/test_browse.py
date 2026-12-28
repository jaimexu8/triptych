from __future__ import annotations

import time
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path

import pytest

from triptych.catalog.db import Connection, connect, natural_key, transaction
from triptych.catalog.migrations import migrate
from triptych.library import browse
from triptych.library.browse import BrowseQuery, Selection
from triptych.vault import SecretKey

ROWS = [
    ("img10.jpg", "image", "jpg", 4000, 3000, None, 500, 10, None),
    ("img2.jpg", "image", "jpg", 1000, 2000, None, 900, 30, 5),
    ("clip.mp4", "video", "mp4", 1920, 1080, 30_000, 5000, 20, None),
    ("Beach.png", "image", "png", 800, 800, None, 100, 40, 1),
    ("walk.mov", "video", "mov", 1280, 720, 5_000, 3000, 50, None),
    ("anim.gif", "image", "gif", 320, 240, None, 50, 60, None),
]


@pytest.fixture
def conn(tmp_path: Path) -> Generator[Connection]:
    key = SecretKey.generate()
    c = connect(tmp_path / "catalog.db", key)
    migrate(c, key, tmp_path / "backups")
    with transaction(c):
        c.execute("INSERT INTO local_folder (id, host_path, added_at) VALUES (1, '/lib', 0)")
        c.execute(
            "INSERT INTO folder (id, source, local_folder_id, parent_id, rel_path, name, name_key) VALUES "
            "(1, 'local', 1, NULL, '', 'lib', 'lib'), (2, 'local', 1, 1, 'sub', 'sub', 'sub'), "
            "(3, 'local', 1, 1, 'Another', 'Another', 'another')"
        )
        for i, (name, kind, ext, w, h, dur, size, mtime, taken) in enumerate(ROWS, start=1):
            c.execute(
                "INSERT INTO media (id, source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
                "width, height, duration_ms, size_bytes, mtime, taken_at, status) "
                "VALUES (?, 'local', 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok')",
                (i, name, name, natural_key(name), kind, ext, w, h, dur, size, mtime, taken),
            )
        c.execute(
            "INSERT INTO media (id, source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
            "size_bytes, mtime, status) VALUES (99, 'local', 1, 2, 'sub/deep.jpg', 'deep.jpg', 'deep.jpg', "
            "'image', 'jpg', 7, 1, 'ok'), (100, 'local', 1, 1, 'gone.jpg', 'gone.jpg', 'gone.jpg', 'image', "
            "'jpg', 1, 1, 'missing')"
        )
        c.execute("INSERT INTO tag (id, name) VALUES (1, 'a'), (2, 'b')")
        c.execute("INSERT INTO media_tag VALUES (4, 1), (4, 2), (3, 1)")
        c.execute("UPDATE media SET important_effective = 1 WHERE id = 5")
    yield c
    c.close()


def names(conn: Connection, sort: browse.SortField, desc: bool = False, seed: int = 0) -> list[str]:
    q = BrowseQuery(view="folder", folder_id=1, sort=sort, desc=desc, seed=seed)
    return [str(i["name"]) for i in browse.page(conn, q, 0, 100) if i["kind"] == "media"]


def test_folders_come_first_then_media(conn: Connection) -> None:
    items = browse.page(conn, BrowseQuery(view="folder", folder_id=1), 0, 100)
    assert [i["kind"] for i in items[:2]] == ["folder", "folder"]
    assert [i["name"] for i in items[:2]] == ["Another", "sub"]
    assert browse.counts(conn, BrowseQuery(view="folder", folder_id=1)) == (2, 6)


def test_sort_by_name_is_natural(conn: Connection) -> None:
    assert names(conn, "name") == ["anim.gif", "Beach.png", "clip.mp4", "img2.jpg", "img10.jpg", "walk.mov"]
    assert names(conn, "name", desc=True)[0] == "walk.mov"


def test_sort_by_type_puts_images_first_then_extension(conn: Connection) -> None:
    assert names(conn, "type") == ["anim.gif", "img2.jpg", "img10.jpg", "Beach.png", "walk.mov", "clip.mp4"]


def test_duration_sorts_images_last_both_ways(conn: Connection) -> None:
    assert names(conn, "duration")[:2] == ["walk.mov", "clip.mp4"]
    assert names(conn, "duration", desc=True)[:2] == ["clip.mp4", "walk.mov"]
    assert set(names(conn, "duration", desc=True)[2:]) == {"anim.gif", "Beach.png", "img2.jpg", "img10.jpg"}


def test_size_modified_resolution_aspect(conn: Connection) -> None:
    assert names(conn, "size")[0] == "anim.gif"
    assert names(conn, "size", desc=True)[0] == "clip.mp4"
    assert names(conn, "modified")[0] == "img10.jpg"
    assert names(conn, "resolution", desc=True)[0] == "img10.jpg"
    assert names(conn, "aspect")[0] == "img2.jpg"
    assert names(conn, "aspect", desc=True)[:2] == ["walk.mov", "clip.mp4"]


def test_taken_falls_back_to_modified(conn: Connection) -> None:
    assert names(conn, "taken")[:3] == ["Beach.png", "img2.jpg", "img10.jpg"]


def test_tag_count_and_importance(conn: Connection) -> None:
    assert names(conn, "tags", desc=True)[:2] == ["Beach.png", "clip.mp4"]
    assert names(conn, "importance")[0] == "walk.mov"
    assert names(conn, "importance", desc=True)[-1] == "walk.mov"


def test_random_is_seeded(conn: Connection) -> None:
    first = names(conn, "random", seed=7)
    assert names(conn, "random", seed=7) == first
    assert sorted(first) == sorted(names(conn, "name"))
    assert any(names(conn, "random", seed=s) != first for s in range(8, 20))


def test_pagination_spans_folders_and_media(conn: Connection) -> None:
    q = BrowseQuery(view="folder", folder_id=1)
    whole = browse.keys(conn, q, 0, 100)
    stitched = browse.keys(conn, q, 0, 1) + browse.keys(conn, q, 1, 3) + browse.keys(conn, q, 4, 100)
    assert stitched == whole
    assert whole[:2] == ["f:3", "f:2"]


def test_flat_and_all_views(conn: Connection) -> None:
    flat = BrowseQuery(view="folder", folder_id=1, flat=True)
    assert browse.counts(conn, flat) == (0, 7)
    sub = BrowseQuery(view="folder", folder_id=2, flat=True)
    assert [i["name"] for i in browse.page(conn, sub, 0, 10)] == ["deep.jpg"]
    assert browse.counts(conn, BrowseQuery(view="all")) == (0, 7)


def test_search_includes_name_matched_folders_first(conn: Connection) -> None:
    q = BrowseQuery(view="all", search="sub")
    items = browse.page(conn, q, 0, 100)
    assert items[0]["kind"] == "folder" and items[0]["name"] == "sub"
    assert any(i["kind"] == "media" and i["name"] == "deep.jpg" for i in items)


def test_search_includes_parent_folder_of_matching_media(conn: Connection) -> None:
    q = BrowseQuery(view="all", search="deep")
    items = browse.page(conn, q, 0, 100)
    names = [(i["kind"], i["name"]) for i in items]
    assert ("folder", "sub") in names
    assert ("media", "deep.jpg") in names
    assert names.index(("folder", "sub")) < names.index(("media", "deep.jpg"))


def test_folder_view_search_filters_sibling_folders(conn: Connection) -> None:
    q = BrowseQuery(view="folder", folder_id=1, search="deep")
    items = browse.page(conn, q, 0, 100)
    folder_names = [i["name"] for i in items if i["kind"] == "folder"]
    assert folder_names == ["sub"]
    assert "Another" not in folder_names


def test_folder_view_search_matches_a_child_through_deeper_hits(conn: Connection) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO folder (id, source, local_folder_id, parent_id, rel_path, name, name_key) VALUES "
            "(4, 'local', 1, 2, 'sub/inner', 'inner', 'inner')"
        )
        conn.execute(
            "INSERT INTO media (id, source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
            "size_bytes, mtime, status) VALUES (300, 'local', 1, 4, 'sub/inner/needle.jpg', 'needle.jpg', "
            "'needle.jpg', 'image', 'jpg', 1, 1, 'ok')"
        )
    at_root = browse.page(conn, BrowseQuery(view="folder", folder_id=1, search="needle"), 0, 100)
    assert [(i["kind"], i["name"]) for i in at_root] == [("folder", "sub")]
    in_sub = browse.page(conn, BrowseQuery(view="folder", folder_id=2, search="needle"), 0, 100)
    assert [(i["kind"], i["name"]) for i in in_sub] == [("folder", "inner")]


def test_listing_totals_match_counts_on_every_page(conn: Connection) -> None:
    for search in ("", "deep", "img", "tag:a", "zzz"):
        for base in (BrowseQuery(view="all"), BrowseQuery(view="folder", folder_id=1)):
            q = replace(base, search=search)
            expected = browse.counts(conn, q)
            every = browse.page(conn, q, 0, 100)
            for offset in range(len(every) + 2):
                found = browse.listing(conn, q, offset, 2)
                assert (found.folders, found.media) == expected
                assert found.items == every[offset : offset + 2]


def test_search_includes_tagged_folder(conn: Connection) -> None:
    with transaction(conn):
        conn.execute("INSERT INTO folder_tag (folder_id, tag_id) VALUES (3, 1)")
    q = BrowseQuery(view="all", search="tag:a")
    items = browse.page(conn, q, 0, 100)
    assert any(i["kind"] == "folder" and i["name"] == "Another" for i in items)
    assert items[0]["kind"] == "folder" or any(i["kind"] == "media" for i in items)


def test_important_view_includes_folders_and_zips(conn: Connection) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO media (id, source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
            "size_bytes, mtime, status, important_effective) VALUES "
            "(200, 'local', 1, 1, 'pack.zip', 'pack.zip', 'pack.zip', 'zip', 'zip', 10, 1, 'ok', 1), "
            "(201, 'local', 1, 1, 'notes.txt', 'notes.txt', 'notes.txt', 'other', 'txt', 10, 1, 'ok', 1)"
        )
        conn.execute("UPDATE folder SET important = 1 WHERE id = 2")
        conn.execute(
            "INSERT INTO folder (id, source, parent_id, rel_path, name, name_key, important) VALUES "
            "(10, 'drive', NULL, 'Archive', 'Archive', 'archive', 1)"
        )
    q = BrowseQuery(view="important")
    assert browse.keys(conn, q, 0, 100) == ["f:2", "m:200", "m:5"]
    assert browse.counts(conn, BrowseQuery(view="important", search="walk")) == (0, 1)


def test_folders_inside_a_favorite_folder_show_as_favorites(conn: Connection) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO folder (id, source, local_folder_id, parent_id, rel_path, name, name_key) VALUES "
            "(20, 'local', 1, 2, 'sub/pack', 'pack', 'pack'), "
            "(21, 'local', 1, 20, 'sub/pack/inner', 'inner', 'inner'), "
            "(22, 'local', 1, 1, 'subway', 'subway', 'subway')"
        )
        conn.execute("UPDATE folder SET important = 1 WHERE id = 2")

    def starred(folder_id: int) -> dict[object, object]:
        q = BrowseQuery(view="folder", folder_id=folder_id)
        return {i["name"]: i["important"] for i in browse.page(conn, q, 0, 100) if i["kind"] == "folder"}

    assert starred(1) == {"Another": False, "sub": True, "subway": False}
    assert starred(2) == {"pack": True}
    assert starred(20) == {"inner": True}
    assert browse.keys(conn, BrowseQuery(view="important"), 0, 100)[:1] == ["f:2"]
    assert "f:20" not in browse.keys(conn, BrowseQuery(view="important"), 0, 100)


def test_selection_summary(conn: Connection) -> None:
    q = BrowseQuery(view="folder", folder_id=1)
    assert browse.summarize(conn, q, Selection(media={1, 2}, folders={2})) == (3, 1400)
    assert browse.summarize(conn, q, Selection(all=True)) == (8, 9550)
    assert browse.summarize(conn, q, Selection(all=True, media={3}, folders={3})) == (6, 4550)
    assert browse.summarize(conn, q, Selection(media={99})) == (0, 0)


def test_breadcrumb_and_preview(conn: Connection) -> None:
    assert [c["name"] for c in browse.breadcrumb(conn, 2)] == ["lib", "sub"]
    preview = browse.folder_preview(conn, 1)
    assert preview["total"] == 7
    assert preview["counts"] == {"image": 5, "video": 2, "zip": 0, "pdf": 0, "other": 0}
    assert len(preview["samples"]) == 7
    assert preview["folders"] == 2


def test_preview_prefers_media_with_thumbnails(conn: Connection) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO asset (media_id, kind, blob_id, bytes, source_mtime, source_size, created_at) "
            "VALUES (99, 'thumb', 'b99', 1, 1, 7, 0), (6, 'thumb', 'b6', 1, 60, 50, 0)"
        )
    preview = browse.folder_preview(conn, 1, samples=3)
    names = [s["name"] for s in preview["samples"]]
    assert names[:2] == ["anim.gif", "deep.jpg"]
    assert [s["has_thumb"] for s in preview["samples"]] == [True, True, False]
    assert len(names) == 3
    assert preview["more"] == preview["total"] - 3


def test_archive_view_resolves_to_the_archive_folder(conn: Connection) -> None:
    q = BrowseQuery(view="archive")
    assert browse.resolve_view(conn, q) == q
    assert browse.counts(conn, q) == (0, 0)
    with transaction(conn):
        conn.execute(
            "INSERT INTO folder (id, source, parent_id, rel_path, name, name_key) VALUES "
            "(30, 'drive', NULL, 'Archive', 'Archive', 'archive')"
        )
        conn.execute(
            "INSERT INTO media (id, source, folder_id, rel_path, name, name_key, type, ext, size_bytes, mtime, status) "
            "VALUES (310, 'drive', 30, 'Archive/old.png', 'old.png', 'old.png', 'image', 'png', 5, 1, 'ok')"
        )
    resolved = browse.resolve_view(conn, q)
    assert (resolved.view, resolved.folder_id) == ("folder", 30)
    assert browse.keys(conn, resolved, 0, 10) == ["m:310"]


def test_drive_folder_preview(conn: Connection) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO folder (id, source, parent_id, rel_path, name, name_key) VALUES "
            "(20, 'drive', NULL, '', 'My Drive', 'my drive'), (21, 'drive', 20, 'Paris', 'Paris', 'paris'), "
            "(22, 'drive', 20, 'Archive', 'Archive', 'archive')"
        )
        conn.execute(
            "INSERT INTO media (id, source, folder_id, rel_path, name, name_key, type, ext, size_bytes, mtime, status) "
            "VALUES (300, 'drive', 21, 'Paris/eiffel.png', 'eiffel.png', 'eiffel.png', 'image', 'png', 5, 1, 'ok'), "
            "(301, 'drive', 22, 'Archive/old.png', 'old.png', 'old.png', 'image', 'png', 5, 1, 'ok')"
        )
    paris = browse.folder_preview(conn, 21)
    assert (paris["total"], paris["counts"]["image"], paris["bytes"]) == (1, 1, 5)
    assert [s["name"] for s in paris["samples"]] == ["eiffel.png"]
    root = browse.folder_preview(conn, 20)
    assert (root["total"], root["folders"]) == (1, 1)
    assert browse.folder_preview(conn, 22)["total"] == 1


def test_selection_summary_handles_huge_selections(tmp_path: Path) -> None:
    key = SecretKey.generate()
    c = connect(tmp_path / "huge.db", key)
    migrate(c, key, tmp_path / "b")
    with transaction(c):
        c.execute("INSERT INTO local_folder (id, host_path, added_at) VALUES (1, '/big', 0)")
        c.execute(
            "INSERT INTO folder (id, source, local_folder_id, rel_path, name, name_key) "
            "VALUES (1, 'local', 1, '', 'big', 'big')"
        )
        c.executemany(
            "INSERT INTO media (id, source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
            "size_bytes, mtime, status) VALUES (?, 'local', 1, 1, ?, ?, ?, 'image', 'jpg', 2, 0, 'ok')",
            [(i, f"f{i}.jpg", f"f{i}.jpg", f"f{i}.jpg") for i in range(1, 40_001)],
        )
    q = BrowseQuery(view="all")
    picked = set(range(1, 35_001))
    assert browse.summarize(c, q, Selection(media=picked)) == (35_000, 70_000)
    assert browse.summarize(c, q, Selection(all=True, media=picked)) == (5_000, 10_000)
    assert browse.summarize(c, q, Selection(media={1, 2})) == (2, 4)
    c.close()


@pytest.mark.slow
def test_sort_queries_stay_fast_at_50k(tmp_path: Path) -> None:
    key = SecretKey.generate()
    c = connect(tmp_path / "big.db", key)
    migrate(c, key, tmp_path / "b")
    with transaction(c):
        c.execute("INSERT INTO local_folder (id, host_path, added_at) VALUES (1, '/big', 0)")
        c.execute(
            "INSERT INTO folder (id, source, local_folder_id, rel_path, name, name_key) "
            "VALUES (1, 'local', 1, '', 'big', 'big')"
        )
        c.executemany(
            "INSERT INTO media (source, local_folder_id, folder_id, rel_path, name, name_key, type, ext, "
            "width, height, duration_ms, size_bytes, mtime, status, content_hash) "
            "VALUES ('local', 1, 1, ?, ?, ?, ?, 'jpg', ?, ?, ?, ?, ?, 'ok', ?)",
            [
                (
                    f"f{i}.jpg",
                    f"f{i}.jpg",
                    natural_key(f"f{i}.jpg"),
                    "video" if i % 7 == 0 else "image",
                    1000 + i % 3000,
                    800 + i % 2000,
                    (i * 37) % 600_000 if i % 7 == 0 else None,
                    i * 13 % 9_000_000,
                    i,
                    f"h{i % 45_000}",
                )
                for i in range(50_000)
            ],
        )
    for sort in browse.SORT_FIELDS:
        q = BrowseQuery(view="all", sort=sort, seed=3)
        start = time.perf_counter()
        browse.counts(c, q)
        browse.page(c, q, 49_000, 200)
        elapsed = time.perf_counter() - start
        assert elapsed < 0.2, f"{sort} took {elapsed:.3f}s"
    c.close()


def test_summarize_rolls_back_on_error(conn: Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(browse, "_stage_ids", broken)
    with pytest.raises(RuntimeError):
        browse.summarize(conn, BrowseQuery(view="all"), Selection(media={1}))
    assert not conn.in_transaction
