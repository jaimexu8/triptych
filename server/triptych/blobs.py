from __future__ import annotations

import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from triptych.vault import FIXED_MTIME, SecretKey

CHUNK = 1 << 20
TAG = 16
SALT = 16
_INFO = b"triptych blob v1"


class BlobCorruptError(Exception):
    pass


def _blob_cipher(store_key: SecretKey, salt: bytes) -> AESGCM:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_INFO)
    return AESGCM(hkdf.derive(store_key.raw()))


def _nonce(index: int, final: bool) -> bytes:
    return index.to_bytes(11, "big") + (b"\x01" if final else b"\x00")


def encrypt(store_key: SecretKey, data: bytes) -> bytes:
    salt = secrets.token_bytes(SALT)
    cipher = _blob_cipher(store_key, salt)
    count = max(1, -(-len(data) // CHUNK))
    parts = [salt]
    for i in range(count):
        chunk = data[i * CHUNK : (i + 1) * CHUNK]
        parts.append(cipher.encrypt(_nonce(i, i == count - 1), chunk, None))
    return b"".join(parts)


def decrypt(store_key: SecretKey, blob: bytes) -> bytes:
    if len(blob) < SALT + TAG:
        raise BlobCorruptError("blob too short")
    cipher = _blob_cipher(store_key, blob[:SALT])
    body = blob[SALT:]
    step = CHUNK + TAG
    count = max(1, -(-len(body) // step))
    out: list[bytes] = []
    try:
        for i in range(count):
            out.append(cipher.decrypt(_nonce(i, i == count - 1), body[i * step : (i + 1) * step], None))
    except Exception as exc:
        raise BlobCorruptError("blob failed authentication") from exc
    return b"".join(out)


def decrypt_range(store_key: SecretKey, path: Path, start: int, length: int) -> bytes:
    size = path.stat().st_size - SALT
    step = CHUNK + TAG
    count = max(1, -(-size // step))
    plain_size = size - count * TAG
    if size < TAG or plain_size < 0:
        raise BlobCorruptError("blob too short")
    end = min(start + length, plain_size)
    if start >= end:
        _verify_final_chunk(store_key, path, count, step)
        return b""
    first, last = start // CHUNK, (end - 1) // CHUNK
    out: list[bytes] = []
    with path.open("rb") as fh:
        cipher = _blob_cipher(store_key, fh.read(SALT))
        for i in range(first, last + 1):
            fh.seek(SALT + i * step)
            try:
                out.append(cipher.decrypt(_nonce(i, i == count - 1), fh.read(step), None))
            except Exception as exc:
                raise BlobCorruptError("blob failed authentication") from exc
    joined = b"".join(out)
    offset = start - first * CHUNK
    return joined[offset : offset + (end - start)]


def _verify_final_chunk(store_key: SecretKey, path: Path, count: int, step: int) -> None:
    with path.open("rb") as fh:
        cipher = _blob_cipher(store_key, fh.read(SALT))
        fh.seek(SALT + (count - 1) * step)
        try:
            cipher.decrypt(_nonce(count - 1, True), fh.read(step), None)
        except Exception as exc:
            raise BlobCorruptError("blob is truncated") from exc


class BlobStore:
    def __init__(self, root: Path, key: SecretKey) -> None:
        self.root = root
        self._key = key

    def path_for(self, blob_id: str) -> Path:
        if len(blob_id) != 32 or any(c not in "0123456789abcdef" for c in blob_id):
            raise ValueError("invalid blob id")
        return self.root / blob_id[:2] / blob_id

    def close(self) -> None:
        self._key.wipe()

    @property
    def key_wiped(self) -> bool:
        return self._key.wiped

    def put(self, data: bytes) -> str:
        blob_id = secrets.token_hex(16)
        path = self.path_for(blob_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(encrypt(self._key, data))
        tmp.replace(path)
        os.utime(path, (FIXED_MTIME, FIXED_MTIME))
        os.utime(path.parent, (FIXED_MTIME, FIXED_MTIME))
        return blob_id

    def get(self, blob_id: str) -> bytes:
        return decrypt(self._key, self.path_for(blob_id).read_bytes())

    def read_range(self, blob_id: str, start: int, length: int) -> bytes:
        return decrypt_range(self._key, self.path_for(blob_id), start, length)

    def delete(self, blob_id: str) -> None:
        self.path_for(blob_id).unlink(missing_ok=True)

    def all_ids(self) -> set[str]:
        if not self.root.is_dir():
            return set()
        return {p.name for shard in self.root.iterdir() if shard.is_dir() for p in shard.iterdir() if len(p.name) == 32}
