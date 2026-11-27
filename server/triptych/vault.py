from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VAULT_FORMAT = 1
KEY_LEN = 32
SALT_LEN = 16
FIXED_MTIME = 946684800
_WRAP_AAD = b"triptych vault key v1"


class WrongPassphraseError(Exception):
    pass


class VaultFormatError(Exception):
    pass


@dataclass(frozen=True)
class KdfParams:
    time_cost: int = 3
    memory_kib: int = 65536
    parallelism: int = 4


class SecretKey:
    def __init__(self, material: bytes | bytearray) -> None:
        if len(material) != KEY_LEN:
            raise ValueError("keys are 32 bytes")
        self._buf: bytearray | None = bytearray(material)

    @staticmethod
    def generate() -> SecretKey:
        return SecretKey(secrets.token_bytes(KEY_LEN))

    def raw(self) -> bytes:
        if self._buf is None:
            raise RuntimeError("key was wiped")
        return bytes(self._buf)

    def derive(self, purpose: str) -> SecretKey:
        hkdf = HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=purpose.encode())
        return SecretKey(hkdf.derive(self.raw()))

    def wipe(self) -> None:
        if self._buf is not None:
            for i in range(len(self._buf)):
                self._buf[i] = 0
            self._buf = None

    @property
    def wiped(self) -> bool:
        return self._buf is None


def derive_kek(passphrase: str, salt: bytes, params: KdfParams) -> SecretKey:
    raw = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_kib,
        parallelism=params.parallelism,
        hash_len=KEY_LEN,
        type=Type.ID,
    )
    return SecretKey(raw)


def _wrap(kek: SecretKey, key: SecretKey) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(kek.raw()).encrypt(nonce, key.raw(), _WRAP_AAD)


def _unwrap(kek: SecretKey, wrapped: bytes) -> SecretKey:
    try:
        return SecretKey(AESGCM(kek.raw()).decrypt(wrapped[:12], wrapped[12:], _WRAP_AAD))
    except InvalidTag as exc:
        raise WrongPassphraseError from exc


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def write_private(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
    os.utime(path, (FIXED_MTIME, FIXED_MTIME))


@dataclass(frozen=True)
class VaultFile:
    path: Path
    salt: bytes
    params: KdfParams
    wrapped_key: bytes

    @staticmethod
    def exists(path: Path) -> bool:
        return path.is_file()

    @staticmethod
    def create(path: Path, passphrase: str, params: KdfParams) -> tuple[VaultFile, SecretKey]:
        if path.exists():
            raise FileExistsError(path)
        key = SecretKey.generate()
        salt = secrets.token_bytes(SALT_LEN)
        kek = derive_kek(passphrase, salt, params)
        vault = VaultFile(path, salt, params, _wrap(kek, key))
        kek.wipe()
        vault.save()
        return vault, key

    @staticmethod
    def load(path: Path) -> VaultFile:
        try:
            doc = json.loads(path.read_text("utf-8"))
            if doc["format"] != VAULT_FORMAT or doc["kdf"]["name"] != "argon2id":
                raise VaultFormatError(f"unsupported vault format {doc['format']}")
            kdf = doc["kdf"]
            return VaultFile(
                path=path,
                salt=base64.b64decode(doc["salt"]),
                params=KdfParams(kdf["t"], kdf["m"], kdf["p"]),
                wrapped_key=base64.b64decode(doc["key"]),
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise VaultFormatError("vault.json is malformed") from exc

    def save(self) -> None:
        doc = {
            "format": VAULT_FORMAT,
            "kdf": {
                "name": "argon2id",
                "t": self.params.time_cost,
                "m": self.params.memory_kib,
                "p": self.params.parallelism,
            },
            "salt": _b64(self.salt),
            "key": _b64(self.wrapped_key),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_private(self.path, json.dumps(doc, indent=2).encode())

    def unlock(self, passphrase: str) -> SecretKey:
        kek = derive_kek(passphrase, self.salt, self.params)
        try:
            return _unwrap(kek, self.wrapped_key)
        finally:
            kek.wipe()

    def rewrap(self, key: SecretKey, new_passphrase: str, params: KdfParams) -> VaultFile:
        salt = secrets.token_bytes(SALT_LEN)
        kek = derive_kek(new_passphrase, salt, params)
        vault = VaultFile(self.path, salt, params, _wrap(kek, key))
        kek.wipe()
        vault.save()
        return vault
