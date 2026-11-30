from __future__ import annotations

from collections.abc import Iterable, Mapping

TAG_PREFIX = "t"
IMPORTANT_KEY = "imp"
MAX_PROPERTIES = 29
MAX_BYTES = 124


def decode_tags(props: Mapping[str, str]) -> set[str]:
    uids: set[str] = set()
    for key, value in props.items():
        if key.startswith(TAG_PREFIX) and key[len(TAG_PREFIX) :].isdigit():
            uids.update(u for u in value.split(",") if u)
    return uids


def decode_important(props: Mapping[str, str]) -> bool:
    return props.get(IMPORTANT_KEY) == "1"


def encode_tags(uids: Iterable[str], current: Mapping[str, str | None]) -> dict[str, str | None]:
    out: dict[str, str | None] = {k: None for k in current if k.startswith(TAG_PREFIX) and k[1:].isdigit()}
    chunk: list[str] = []
    index = 0

    def flush() -> None:
        nonlocal index, chunk
        if chunk:
            out[f"{TAG_PREFIX}{index}"] = ",".join(chunk)
            index += 1
            chunk = []

    for uid in sorted(set(uids)):
        key = f"{TAG_PREFIX}{index}"
        if len(key) + len(",".join([*chunk, uid])) > MAX_BYTES:
            flush()
        chunk.append(uid)
        if index >= MAX_PROPERTIES:
            raise ValueError("too many tags on one file for Drive")
    flush()
    return out
