from __future__ import annotations

import pytest

from triptych.drive.props import decode_important, decode_tags, encode_tags


def test_tags_round_trip_through_packed_properties() -> None:
    uids = {f"{n:010x}" for n in range(300)}
    props = encode_tags(uids, {})
    assert all(len(k) + len(v or "") <= 124 for k, v in props.items())
    assert len(props) <= 29
    assert decode_tags({k: v for k, v in props.items() if v}) == uids


def test_encoding_clears_keys_it_no_longer_uses() -> None:
    old = encode_tags({f"{n:010x}" for n in range(30)}, {})
    new = encode_tags({"aaaaaaaaaa"}, {k: v for k, v in old.items() if v})
    assert new["t0"] == "aaaaaaaaaa"
    assert new["t1"] is None
    assert decode_tags({k: v for k, v in new.items() if v}) == {"aaaaaaaaaa"}


def test_other_properties_are_left_alone_and_importance_reads() -> None:
    props = {"imp": "1", "other": "x", "t0": "abc"}
    assert decode_tags(props) == {"abc"}
    assert decode_important(props)
    assert "other" not in encode_tags({"abc"}, props)


def test_too_many_tags_is_refused() -> None:
    with pytest.raises(ValueError, match="too many"):
        encode_tags({f"{n:010x}" for n in range(400)}, {})
