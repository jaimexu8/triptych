from __future__ import annotations

from contextvars import ContextVar

current_origin: ContextVar[str | None] = ContextVar("current_origin", default=None)


def device_label(user_agent: str) -> str:
    if "iPhone" in user_agent or "iPad" in user_agent:
        return "iPhone or iPad"
    if "Macintosh" in user_agent:
        return "Mac"
    if "Windows" in user_agent:
        return "Windows"
    if "Android" in user_agent:
        return "Android"
    if "Linux" in user_agent:
        return "Linux"
    return "Browser"
