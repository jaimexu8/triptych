from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from triptych.catalog import migrations
from triptych.catalog.db import Catalog, WrongKeyError, connect, natural_key, transaction
from triptych.catalog.files import catalog_path
from triptych.catalog.migrations import Migration, SchemaTooNewError, migrate, schema_version
from triptych.vault import SecretKey


def test_catalog_is_encrypted_and_needs_its_key(tmp_path: Path) -> None:
    key = SecretKey.generate()
    path = tmp_path / "catalog.db"
    conn = connect(path, key)
    migrate(conn, key, tmp_path / "backups")
    with transaction(conn):
        conn.execute("INSERT INTO setting (key, value) VALUES ('secret_name', '\"beach_party.jpg\"')")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    raw = path.read_bytes()
    assert not raw.startswith(b"SQLite format 3")
    assert b"beach_party" not in raw
    assert b"CREATE TABLE" not in raw
    with pytest.raises(WrongKeyError):
        connect(path, SecretKey.generate())
    again = connect(path, key)
    assert again.execute("SELECT value FROM setting WHERE key = 'secret_name'").fetchone()[0] == '"beach_party.jpg"'
    again.close()


def test_fresh_migrate_reaches_latest_and_is_idempotent(tmp_path: Path) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    assert migrate(conn, key, tmp_path / "backups") == list(range(1, migrations.latest_version() + 1))
    assert schema_version(conn) == migrations.latest_version()
    assert migrate(conn, key, tmp_path / "backups") == []
    assert not (tmp_path / "backups").exists()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    assert {"media", "folder", "local_folder", "tag", "media_tag", "asset", "media_fts"} <= tables
    assert "tag_group" not in tables
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'tag_name_ci'").fetchone()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_upgrade_backs_up_catalog_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    migrate(conn, key, tmp_path / "backups")
    with transaction(conn):
        conn.execute("INSERT INTO setting (key, value) VALUES ('kept', '1')")
    base = migrations.load_migrations()
    extra = Migration(len(base) + 1, f"{len(base) + 1:04d}_extra.sql", "CREATE TABLE extra (id INTEGER PRIMARY KEY);")
    monkeypatch.setattr(migrations, "load_migrations", lambda: [*base, extra])
    assert migrate(conn, key, tmp_path / "backups") == [extra.version]
    backups = list((tmp_path / "backups").glob("catalog-v*.db"))
    assert [b.name for b in backups] == [f"catalog-v{len(base):04d}-000001.db"]
    assert not backups[0].read_bytes().startswith(b"SQLite format 3")
    restored = connect(backups[0], key)
    assert schema_version(restored) == len(base)
    assert restored.execute("SELECT value FROM setting WHERE key = 'kept'").fetchone()[0] == "1"
    assert restored.execute("SELECT count(*) FROM sqlite_master WHERE name = 'extra'").fetchone()[0] == 0
    restored.close()
    conn.close()


def test_backup_names_use_a_counter_not_a_time(tmp_path: Path) -> None:
    (tmp_path / "catalog-v0001-000001.db").write_bytes(b"")
    (tmp_path / "catalog-v0002-000007.db").write_bytes(b"")
    assert migrations.next_backup_path(tmp_path, 3).name == "catalog-v0003-000008.db"
    assert migrations.next_backup_path(tmp_path / "empty", 1).name == "catalog-v0001-000001.db"


def test_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    migrate(conn, key, tmp_path / "backups")
    base = migrations.load_migrations()
    broken = Migration(len(base) + 1, "x", "CREATE TABLE half (id INTEGER); THIS IS NOT SQL;")
    monkeypatch.setattr(migrations, "load_migrations", lambda: [*base, broken])
    with pytest.raises(Exception, match="syntax error"):
        migrate(conn, key, tmp_path / "backups")
    assert schema_version(conn) == len(base)
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'half'").fetchone()[0] == 0
    conn.close()


def test_newer_schema_is_refused(tmp_path: Path) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    conn.execute(f"PRAGMA user_version = {migrations.latest_version() + 1}")
    with pytest.raises(SchemaTooNewError):
        migrate(conn, key, tmp_path / "backups")
    conn.close()


def test_dev_catalog_copies_newest_older_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from triptych.catalog import files

    (tmp_path / "catalog.v0001.db").write_bytes(b"one")
    (tmp_path / "catalog.v0002.db").write_bytes(b"two")
    monkeypatch.setattr(files, "latest_version", lambda: 3)
    target = catalog_path(tmp_path, versioned=True)
    assert target.name == "catalog.v0003.db"
    assert target.read_bytes() == b"two"
    assert (tmp_path / "catalog.v0002.db").read_bytes() == b"two"
    assert catalog_path(tmp_path, versioned=False).name == "catalog.db"


def test_natural_key_orders_numbers_naturally() -> None:
    names = ["img10.jpg", "img2.jpg", "IMG1.jpg", "img02b.jpg", "beach.jpg"]
    assert sorted(names, key=natural_key) == ["beach.jpg", "IMG1.jpg", "img2.jpg", "img02b.jpg", "img10.jpg"]


def test_tag_count_trigger(tmp_path: Path) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    migrate(conn, key, tmp_path / "backups")
    with transaction(conn):
        conn.execute(
            "INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime) "
            "VALUES (1, 'local', 'a.jpg', 'a.jpg', 'a.jpg', 'image', 'jpg', 0)"
        )
        conn.execute("INSERT INTO tag (id, name) VALUES (1, 'beach'), (2, 'sunset')")
        conn.execute("INSERT INTO media_tag VALUES (1, 1), (1, 2)")
    assert conn.execute("SELECT tag_count FROM media WHERE id = 1").fetchone()[0] == 2
    with transaction(conn):
        conn.execute("DELETE FROM media_tag WHERE tag_id = 1")
    assert conn.execute("SELECT tag_count FROM media WHERE id = 1").fetchone()[0] == 1
    conn.close()


def test_transaction_retries_when_catalog_is_briefly_locked(tmp_path: Path) -> None:
    key = SecretKey.generate()
    path = tmp_path / "catalog.db"
    writer = connect(path, key)
    migrate(writer, key, tmp_path / "backups")
    reader = connect(path, key)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO setting (key, value) VALUES ('held', '1')")
    done = threading.Event()
    errors: list[BaseException] = []

    def other() -> None:
        try:
            with transaction(reader):
                reader.execute("INSERT INTO setting (key, value) VALUES ('other', '1')")
            done.set()
        except BaseException as exc:
            errors.append(exc)
            done.set()

    thread = threading.Thread(target=other)
    thread.start()
    time.sleep(0.2)
    writer.execute("COMMIT")
    assert done.wait(5)
    thread.join(timeout=5)
    assert errors == []
    assert reader.execute("SELECT value FROM setting WHERE key = 'other'").fetchone()[0] == "1"
    writer.close()
    reader.close()


OLD_JOB_ORIGIN = """
ALTER TABLE export_job ADD COLUMN origin TEXT;
CREATE TABLE pending_extract (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id INTEGER NOT NULL,
    media_only INTEGER NOT NULL CHECK (media_only IN (0, 1)),
    archive INTEGER NOT NULL CHECK (archive IN (0, 1)),
    password TEXT,
    origin TEXT,
    folder_id INTEGER,
    created_at INTEGER NOT NULL
);
"""


def test_catalog_with_job_origin_numbered_21_still_gets_nested_tags(tmp_path: Path) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    for m in migrations.load_migrations()[:20]:
        conn.executescript(f"BEGIN IMMEDIATE;\n{m.sql}\nPRAGMA user_version = {m.version};\nCOMMIT;")
    conn.executescript(f"BEGIN IMMEDIATE;\n{OLD_JOB_ORIGIN}\nPRAGMA user_version = 21;\nCOMMIT;")
    with transaction(conn):
        conn.execute("INSERT INTO tag_group (id, name, uid) VALUES (1, 'People', 'g1')")
        conn.execute("INSERT INTO tag (id, group_id, name, uid) VALUES (5, 1, 'Ana', 't5')")
        conn.execute("INSERT INTO pending_extract (media_id, media_only, archive, created_at) VALUES (9, 0, 1, 1)")

    assert migrate(conn, key, tmp_path / "backups") == list(range(22, migrations.latest_version() + 1))

    tag_cols = {r[1] for r in conn.execute("PRAGMA table_info(tag)")}
    assert "group_id" not in tag_cols
    assert "parent_id" in tag_cols
    parent = conn.execute("SELECT parent_id FROM tag WHERE name = 'Ana'").fetchone()[0]
    assert conn.execute("SELECT name FROM tag WHERE id = ?", (parent,)).fetchone()[0] == "People"
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'tag_group'").fetchone()
    assert "origin" in {r[1] for r in conn.execute("PRAGMA table_info(export_job)")}
    assert conn.execute("SELECT media_id FROM pending_extract").fetchone()[0] == 9
    conn.close()


def test_catalog_closes_connections_of_finished_threads(tmp_path: Path) -> None:
    key = SecretKey.generate()
    catalog = Catalog(tmp_path / "catalog.db", key)

    def use() -> None:
        catalog.conn().execute("SELECT 1")

    for _ in range(20):
        worker = threading.Thread(target=use)
        worker.start()
        worker.join()
    use()
    assert catalog.open_connections <= 2
    catalog.close()
