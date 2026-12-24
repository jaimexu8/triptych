from __future__ import annotations

import io
import logging
from collections.abc import Generator

import pytest

from triptych.private_log import hide_error_messages


@pytest.fixture
def output() -> Generator[io.StringIO]:
    factory = logging.getLogRecordFactory()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("uvicorn.error")
    logger.addHandler(handler)
    hide_error_messages()
    yield stream
    logger.removeHandler(handler)
    logging.setLogRecordFactory(factory)


def test_logged_errors_keep_their_location_but_not_their_message(output: io.StringIO) -> None:
    try:
        try:
            raise KeyError("https://secret.test/name")
        except KeyError as exc:
            raise RuntimeError("secret file") from exc
    except RuntimeError:
        logging.getLogger("uvicorn.error").exception("request failed")

    text = output.getvalue()
    assert "request failed" in text
    assert "RuntimeError\n" in text
    assert "KeyError\n" in text
    assert "test_private_log.py" in text
    assert "secret" not in text
