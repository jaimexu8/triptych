from __future__ import annotations

import json
from pathlib import Path

import pytest

from triptych import blobs
from triptych.blobs import BlobCorruptError, BlobStore
from triptych.vault import FIXED_MTIME, KdfParams, SecretKey, VaultFile, WrongPassphraseError

FAST_KDF = KdfParams(time_cost=1, memory_kib=8, parallelism=1)


def test_vault_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "vault.json"
    vault, key = VaultFile.create(path, "hunter2 hunter2", FAST_KDF)
    assert VaultFile.load(path).unlock("hunter2 hunter2").raw() == key.raw()
    with pytest.raises(WrongPassphraseError):
        vault.unlock("wrong passphrase")


def test_vault_file_holds_only_format_and_salt(tmp_path: Path) -> None:
    path = tmp_path / "vault.json"
    _, key = VaultFile.create(path, "hunter2 hunter2", FAST_KDF)
    doc = json.loads(path.read_text())
    assert set(doc) == {"format", "kdf", "salt", "key"}
    assert key.raw().hex() not in path.read_text()
    assert path.stat().st_mode & 0o077 == 0
    assert int(path.stat().st_mtime) == FIXED_MTIME


def test_rewrap_changes_passphrase_but_not_key(tmp_path: Path) -> None:
    path = tmp_path / "vault.json"
    vault, key = VaultFile.create(path, "old passphrase", FAST_KDF)
    vault.rewrap(key, "new passphrase", FAST_KDF)
    reloaded = VaultFile.load(path)
    assert reloaded.unlock("new passphrase").raw() == key.raw()
    with pytest.raises(WrongPassphraseError):
        reloaded.unlock("old passphrase")


def test_secret_key_wipe() -> None:
    key = SecretKey.generate()
    key.wipe()
    assert key.wiped
    with pytest.raises(RuntimeError):
        key.raw()


def test_derived_keys_differ_by_purpose() -> None:
    key = SecretKey.generate()
    assert key.derive("catalog").raw() != key.derive("thumbs").raw()
    assert key.derive("catalog").raw() == key.derive("catalog").raw()


@pytest.mark.parametrize("size", [0, 1, blobs.CHUNK - 1, blobs.CHUNK, blobs.CHUNK * 2 + 17])
def test_blob_round_trip(size: int) -> None:
    key = SecretKey.generate()
    data = bytes(i % 251 for i in range(size))
    sealed = blobs.encrypt(key, data)
    assert blobs.decrypt(key, sealed) == data
    if size >= 16:
        assert data[:16] not in sealed


def test_blob_tamper_and_truncation_detected() -> None:
    key = SecretKey.generate()
    sealed = bytearray(blobs.encrypt(key, b"x" * (blobs.CHUNK + 10)))
    sealed[40] ^= 1
    with pytest.raises(BlobCorruptError):
        blobs.decrypt(key, bytes(sealed))
    whole = blobs.encrypt(key, b"y" * (blobs.CHUNK * 2))
    with pytest.raises(BlobCorruptError):
        blobs.decrypt(key, whole[: blobs.SALT + blobs.CHUNK + blobs.TAG])


def test_blob_wrong_key_fails() -> None:
    sealed = blobs.encrypt(SecretKey.generate(), b"secret")
    with pytest.raises(BlobCorruptError):
        blobs.decrypt(SecretKey.generate(), sealed)


def test_decrypt_range_reads_only_needed_chunks(tmp_path: Path) -> None:
    key = SecretKey.generate()
    store = BlobStore(tmp_path / "blobs", key)
    data = bytes(i % 253 for i in range(blobs.CHUNK * 3 + 100))
    blob_id = store.put(data)
    path = store.path_for(blob_id)
    assert store.plain_size(blob_id) == len(data)
    assert blobs.decrypt_range(key, path, blobs.CHUNK - 5, 10) == data[blobs.CHUNK - 5 : blobs.CHUNK + 5]
    assert blobs.decrypt_range(key, path, len(data) - 3, 100) == data[-3:]
    assert blobs.decrypt_range(key, path, len(data) + 5, 10) == b""


def test_decrypt_range_detects_truncation(tmp_path: Path) -> None:
    key = SecretKey.generate()
    store = BlobStore(tmp_path / "blobs", key)
    path = store.path_for(store.put(bytes(blobs.CHUNK * 2 + 50)))
    whole = path.read_bytes()
    path.write_bytes(whole[: blobs.SALT + blobs.CHUNK + blobs.TAG])
    with pytest.raises(BlobCorruptError):
        blobs.decrypt_range(key, path, blobs.CHUNK * 2, 10)
    with pytest.raises(BlobCorruptError):
        blobs.decrypt_range(key, path, 0, blobs.CHUNK + 5)
    path.write_bytes(whole[:10])
    with pytest.raises(BlobCorruptError):
        blobs.decrypt_range(key, path, 0, 5)


def test_blob_store_wipes_its_key_on_close(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "blobs", SecretKey.generate())
    store.close()
    assert store.key_wiped


def test_blob_store_layout(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "thumbs", SecretKey.generate())
    blob_id = store.put(b"hello")
    path = store.path_for(blob_id)
    assert path.parent.name == blob_id[:2]
    assert path.suffix == ""
    assert int(path.stat().st_mtime) == FIXED_MTIME
    assert store.get(blob_id) == b"hello"
    assert store.all_ids() == {blob_id}
    store.delete(blob_id)
    assert store.all_ids() == set()
    with pytest.raises(ValueError):
        store.path_for("../etc/passwd")
