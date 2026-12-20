from __future__ import annotations

import io
import os
import secrets
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Self

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from triptych.vault import FIXED_MTIME, SecretKey

CHUNK = 1 << 20
TAG = 16
SALT = 16
_INFO = b"triptych blob v1"
SEALED_MAGIC = b"TRPTSEAL"
PUBLIC_LEN = 32
SEALED_HEADER = len(SEALED_MAGIC) + PUBLIC_LEN
_SEAL_INFO = b"triptych sealed blob v1"
_HEX = frozenset("0123456789abcdef")


class BlobCorruptError(Exception):
    pass


def _blob_cipher(store_key: SecretKey, salt: bytes) -> AESGCM:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_INFO)
    return AESGCM(hkdf.derive(store_key.raw()))


def seal_private_key(store_key: SecretKey) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(store_key.derive("seal").raw())


def _sealed_cipher(shared: bytes, ephemeral: bytes, recipient: bytes) -> AESGCM:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=ephemeral + recipient, info=_SEAL_INFO)
    return AESGCM(hkdf.derive(shared))


def _seal_start(recipient: bytes) -> tuple[bytes, AESGCM]:
    ephemeral = X25519PrivateKey.generate()
    eph_public = ephemeral.public_key().public_bytes_raw()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient))
    return SEALED_MAGIC + eph_public, _sealed_cipher(shared, eph_public, recipient)


def _reader(store_key: SecretKey, head: bytes) -> tuple[AESGCM, int]:
    if head.startswith(SEALED_MAGIC) and len(head) >= SEALED_HEADER:
        private = seal_private_key(store_key)
        eph_public = head[len(SEALED_MAGIC) : SEALED_HEADER]
        try:
            shared = private.exchange(X25519PublicKey.from_public_bytes(eph_public))
        except ValueError as exc:
            raise BlobCorruptError("blob has a bad sealed header") from exc
        return _sealed_cipher(shared, eph_public, private.public_key().public_bytes_raw()), SEALED_HEADER
    return _blob_cipher(store_key, head[:SALT]), SALT


def seal_bytes(recipient: bytes, data: bytes) -> bytes:
    header, cipher = _seal_start(recipient)
    return header + cipher.encrypt(_nonce(0, True), data, None)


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
    cipher, header = _reader(store_key, blob[:SEALED_HEADER])
    body = blob[header:]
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
    step = CHUNK + TAG
    with path.open("rb") as fh:
        cipher, header = _reader(store_key, fh.read(SEALED_HEADER))
        size = os.fstat(fh.fileno()).st_size - header
        count = max(1, -(-size // step))
        plain_size = size - count * TAG
        if size < TAG or plain_size < 0:
            raise BlobCorruptError("blob too short")
        end = min(start + length, plain_size)
        if start >= end:
            fh.seek(header + (count - 1) * step)
            try:
                cipher.decrypt(_nonce(count - 1, True), fh.read(step), None)
            except Exception as exc:
                raise BlobCorruptError("blob is truncated") from exc
            return b""
        first, last = start // CHUNK, (end - 1) // CHUNK
        out: list[bytes] = []
        for i in range(first, last + 1):
            fh.seek(header + i * step)
            try:
                out.append(cipher.decrypt(_nonce(i, i == count - 1), fh.read(step), None))
            except Exception as exc:
                raise BlobCorruptError("blob failed authentication") from exc
    joined = b"".join(out)
    offset = start - first * CHUNK
    return joined[offset : offset + (end - start)]


def open_sealed(store_key: SecretKey, sealed: bytes) -> bytes:
    if not sealed.startswith(SEALED_MAGIC):
        raise BlobCorruptError("not a sealed record")
    cipher, header = _reader(store_key, sealed[:SEALED_HEADER])
    try:
        return cipher.decrypt(_nonce(0, True), sealed[header:], None)
    except Exception as exc:
        raise BlobCorruptError("sealed record failed authentication") from exc


def _write_chunks(
    path: Path,
    header: bytes,
    cipher: AESGCM,
    pieces: Iterable[bytes],
    observe: Callable[[float, int], None] | None,
) -> None:
    tmp = path.with_name(path.name + ".part")
    try:
        with tmp.open("wb") as fh:
            fh.write(header)
            index = 0
            pending = bytearray()
            for piece in pieces:
                pending.extend(piece)
                start = 0
                while len(pending) - start > CHUNK:
                    sealed = cipher.encrypt(_nonce(index, False), memoryview(pending)[start : start + CHUNK], None)
                    began = time.monotonic()
                    fh.write(sealed)
                    if observe is not None:
                        observe(time.monotonic() - began, len(sealed))
                    start += CHUNK
                    index += 1
                if start:
                    del pending[:start]
            sealed = cipher.encrypt(_nonce(index, True), pending, None)
            began = time.monotonic()
            fh.write(sealed)
            if observe is not None:
                observe(time.monotonic() - began, len(sealed))
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.utime(path, (FIXED_MTIME, FIXED_MTIME))
    os.utime(path.parent, (FIXED_MTIME, FIXED_MTIME))


def blob_path(root: Path, blob_id: str) -> Path:
    if len(blob_id) != 32 or any(c not in _HEX for c in blob_id):
        raise ValueError("invalid blob id")
    return root / blob_id[:2] / blob_id


def new_blob_id() -> str:
    return secrets.token_hex(16)


class SealedWriter:
    def __init__(self, root: Path, recipient: bytes) -> None:
        self.root = root
        self._recipient = recipient

    def seal(self, data: bytes) -> bytes:
        return seal_bytes(self._recipient, data)

    def put_stream(self, blob_id: str, pieces: Iterable[bytes]) -> None:
        path = blob_path(self.root, blob_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        header, cipher = _seal_start(self._recipient)
        _write_chunks(path, header, cipher, pieces, None)


class BlobStream:
    def __init__(self, key: SecretKey, path: Path) -> None:
        step = CHUNK + TAG
        fh = path.open("rb")
        try:
            cipher, header = _reader(key, fh.read(SEALED_HEADER))
            size = os.fstat(fh.fileno()).st_size - header
            count = max(1, -(-size // step))
            plain = size - count * TAG
            if size < TAG or plain < 0:
                raise BlobCorruptError("blob too short")
            fh.seek(header + (count - 1) * step)
            try:
                last_chunk = cipher.decrypt(_nonce(count - 1, True), fh.read(step), None)
            except Exception as exc:
                raise BlobCorruptError("blob is truncated") from exc
        except BaseException:
            fh.close()
            raise
        self._fh = fh
        self._cipher = cipher
        self._header = header
        self._count = count
        self.size = plain
        self._pos = 0
        self._cached_index: int | None = count - 1
        self._cached_chunk: bytes = last_chunk
        self.chunks_decrypted = 1

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._cached_index = None
        self._cached_chunk = b""
        self._fh.close()

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET, /) -> int:
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self.size + offset
        else:
            raise ValueError(f"invalid whence: {whence}")
        if target < 0:
            raise ValueError(f"negative seek position: {target}")
        self._pos = target
        return self._pos

    def _decrypt_chunk(self, index: int) -> bytes:
        step = CHUNK + TAG
        self._fh.seek(self._header + index * step)
        try:
            plain = self._cipher.decrypt(_nonce(index, index == self._count - 1), self._fh.read(step), None)
        except Exception as exc:
            raise BlobCorruptError("blob failed authentication") from exc
        self.chunks_decrypted += 1
        return plain

    def _read_chunk(self, index: int) -> bytes:
        if self._cached_index != index:
            self._cached_chunk = self._decrypt_chunk(index)
            self._cached_index = index
        return self._cached_chunk

    def read(self, size: int = -1, /) -> bytes:
        if self._pos >= self.size or size == 0:
            return b""
        want = self.size - self._pos if size < 0 else min(size, self.size - self._pos)
        start = self._pos
        end = start + want
        first, last = start // CHUNK, (end - 1) // CHUNK
        if first == last:
            chunk = self._read_chunk(first)
            offset = start - first * CHUNK
            self._pos = end
            return chunk[offset : offset + want]
        out = [self._read_chunk(i) for i in range(first, last + 1)]
        joined = b"".join(out)
        offset = start - first * CHUNK
        self._pos = end
        return joined[offset : offset + want]


class BlobStore:
    def __init__(self, root: Path, key: SecretKey) -> None:
        self.root = root
        self._key = key

    def path_for(self, blob_id: str) -> Path:
        return blob_path(self.root, blob_id)

    def public_key(self) -> bytes:
        return seal_private_key(self._key).public_key().public_bytes_raw()

    def open_sealed(self, sealed: bytes) -> bytes:
        return open_sealed(self._key, sealed)

    def close(self) -> None:
        self._key.wipe()

    @property
    def key_wiped(self) -> bool:
        return self._key.wiped

    def put(self, data: bytes, observe: Callable[[float, int], None] | None = None) -> str:
        return self.put_stream((data,), observe)

    def put_stream(self, pieces: Iterable[bytes], observe: Callable[[float, int], None] | None = None) -> str:
        blob_id = new_blob_id()
        path = self.path_for(blob_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        salt = secrets.token_bytes(SALT)
        _write_chunks(path, salt, _blob_cipher(self._key, salt), pieces, observe)
        return blob_id

    def exists(self, blob_id: str) -> bool:
        return self.path_for(blob_id).is_file()

    def plain_size(self, blob_id: str) -> int:
        path = self.path_for(blob_id)
        step = CHUNK + TAG
        with path.open("rb") as fh:
            cipher, header = _reader(self._key, fh.read(SEALED_HEADER))
            size = os.fstat(fh.fileno()).st_size - header
            count = max(1, -(-size // step))
            plain = size - count * TAG
            if size < TAG or plain < 0:
                raise BlobCorruptError("blob too short")
            fh.seek(header + (count - 1) * step)
            try:
                cipher.decrypt(_nonce(count - 1, True), fh.read(step), None)
            except Exception as exc:
                raise BlobCorruptError("blob is truncated") from exc
            return plain

    def sweep_partials(self) -> int:
        if not self.root.is_dir():
            return 0
        removed = 0
        for shard in self.root.iterdir():
            if shard.is_dir():
                for part in shard.glob("*.part"):
                    part.unlink(missing_ok=True)
                    removed += 1
        return removed

    def get(self, blob_id: str) -> bytes:
        return decrypt(self._key, self.path_for(blob_id).read_bytes())

    def open_plain(self, blob_id: str) -> BlobStream:
        return BlobStream(self._key, self.path_for(blob_id))

    def copy_plain(self, blob_id: str, dest: BinaryIO) -> int:
        path = self.path_for(blob_id)
        step = CHUNK + TAG
        written = 0
        with path.open("rb") as fh:
            cipher, header = _reader(self._key, fh.read(SEALED_HEADER))
            size = os.fstat(fh.fileno()).st_size - header
            count = max(1, -(-size // step))
            if size < TAG or size - count * TAG < 0:
                raise BlobCorruptError("blob too short")
            for i in range(count):
                fh.seek(header + i * step)
                try:
                    chunk = cipher.decrypt(_nonce(i, i == count - 1), fh.read(step), None)
                except Exception as exc:
                    raise BlobCorruptError("blob failed authentication") from exc
                dest.write(chunk)
                written += len(chunk)
        return written

    def read_range(self, blob_id: str, start: int, length: int) -> bytes:
        return decrypt_range(self._key, self.path_for(blob_id), start, length)

    def iter_range(self, blob_id: str, start: int, end: int, chunk_size: int = 256 * 1024) -> Iterator[bytes]:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        if start > end:
            return
        if start < 0:
            raise ValueError("start must be non-negative")
        with self.open_plain(blob_id) as stream:
            if start >= stream.size:
                return
            stop = min(end, stream.size - 1)
            stream.seek(start)
            remaining = stop - start + 1
            while remaining > 0:
                piece = stream.read(min(chunk_size, remaining))
                if not piece:
                    return
                remaining -= len(piece)
                yield piece

    def delete(self, blob_id: str) -> None:
        self.path_for(blob_id).unlink(missing_ok=True)

    def all_ids(self) -> set[str]:
        if not self.root.is_dir():
            return set()
        return {
            p.name
            for shard in self.root.iterdir()
            if shard.is_dir()
            for p in shard.iterdir()
            if len(p.name) == 32 and all(c in _HEX for c in p.name)
        }
