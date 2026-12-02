from __future__ import annotations

import pytest

from triptych.library.search_parser import (
    AndNode,
    FilterNode,
    FlagNode,
    Node,
    NotNode,
    OrNode,
    TextNode,
    parse_query,
)

TABLE_TEST_CASES: list[tuple[str, Node]] = [
    # Plain text queries
    ("beach", TextNode("beach")),
    ("beach sunset", AndNode((TextNode("beach"), TextNode("sunset")))),
    ('"day one"', TextNode("day one", quoted=True)),
    # Boolean logic & grouping
    (
        "beach OR sunset",
        OrNode((TextNode("beach"), TextNode("sunset"))),
    ),
    (
        "beach | sunset",
        OrNode((TextNode("beach"), TextNode("sunset"))),
    ),
    (
        "(beach OR lake) -blurry",
        AndNode((OrNode((TextNode("beach"), TextNode("lake"))), NotNode(TextNode("blurry")))),
    ),
    (
        "NOT blurry",
        NotNode(TextNode("blurry")),
    ),
    (
        "!blurry",
        NotNode(TextNode("blurry")),
    ),
    # Fields and operators
    ("tag:beach", FilterNode("tag", ":", "beach")),
    ("tag:rating:1", FilterNode("tag", ":", "rating:1")),
    ("tag:People/Alice", FilterNode("tag", ":", "People/Alice")),
    ("tag : rating : 1", FilterNode("tag", ":", "rating:1")),
    ("tag = rating/1", FilterNode("tag", "=", "rating/1")),
    ("tag != blurry", FilterNode("tag", "!=", "blurry")),
    ("tag is beach", FilterNode("tag", "is", "beach")),
    ("tag is not blurry", FilterNode("tag", "is not", "blurry")),
    ("size > 500MB", FilterNode("size", ">", "500MB")),
    ("size>500MB", FilterNode("size", ">", "500MB")),
    ("size:10MB..50MB", FilterNode("size", ":", "10MB..50MB")),
    ("duration:10s..2m", FilterNode("duration", ":", "10s..2m")),
    ("width>=3840", FilterNode("width", ">=", "3840")),
    ("width >= 3840", FilterNode("width", ">=", "3840")),
    ("res:4k", FilterNode("res", ":", "4k")),
    ("aspect:16x9", FilterNode("aspect", ":", "16x9")),
    ("name:IMG_*", FilterNode("name", ":", "IMG_*")),
    ('name:"day one"', FilterNode("name", ":", "day one")),
    ("in:here", FilterNode("in", ":", "here")),
    ('in:"Trips/2024"', FilterNode("in", ":", "Trips/2024")),
    ("group:People", FilterNode("group", ":", "People")),
    ("group != Status", FilterNode("group", "!=", "Status")),
    # Negated filters and comparisons
    ('-tag:"New York"', NotNode(FilterNode("tag", ":", "New York"))),
    ('!tag:"New York"', NotNode(FilterNode("tag", ":", "New York"))),
    ('NOT tag:"New York"', NotNode(FilterNode("tag", ":", "New York"))),
    (
        '-tag:"New York" beach',
        AndNode((NotNode(FilterNode("tag", ":", "New York")), TextNode("beach"))),
    ),
    (
        'beach -tag:"New York"',
        AndNode((TextNode("beach"), NotNode(FilterNode("tag", ":", "New York")))),
    ),
    ('-name:"day one"', NotNode(FilterNode("name", ":", "day one"))),
    ('!in:"Trips/2024"', NotNode(FilterNode("in", ":", "Trips/2024"))),
    ('-group:"My Group"', NotNode(FilterNode("group", ":", "My Group"))),
    ('-tag:"People/New York"', NotNode(FilterNode("tag", ":", "People/New York"))),
    ("-size>10MB", NotNode(FilterNode("size", ">", "10MB"))),
    ("!size>=10MB", NotNode(FilterNode("size", ">=", "10MB"))),
    ("-duration<30s", NotNode(FilterNode("duration", "<", "30s"))),
    ("!duration<=30s", NotNode(FilterNode("duration", "<=", "30s"))),
    ("-size > 10MB", NotNode(FilterNode("size", ">", "10MB"))),
    ("-duration < 30s", NotNode(FilterNode("duration", "<", "30s"))),
    ('-tag : "New York"', NotNode(FilterNode("tag", ":", "New York"))),
    ('-tag != "New York"', NotNode(FilterNode("tag", "!=", "New York"))),
    ("-is : video", NotNode(FlagNode("video"))),
    (
        '(-tag:"New York" OR -tag:"Los Angeles") is:image',
        AndNode(
            (
                OrNode(
                    (
                        NotNode(FilterNode("tag", ":", "New York")),
                        NotNode(FilterNode("tag", ":", "Los Angeles")),
                    )
                ),
                FlagNode("image"),
            )
        ),
    ),
    # Flags
    ("is:important", FlagNode("important")),
    ("is:favorite", FlagNode("favorite")),
    ("is:video", FlagNode("video")),
    ("is:untagged", FlagNode("untagged")),
    ("is:portrait", FlagNode("portrait")),
    ("-is:video", NotNode(FlagNode("video"))),
    ("is : video", FlagNode("video")),
    # Mixed real-world query from PRD
    (
        "beach tag:rating:1 tag != h",
        AndNode((TextNode("beach"), FilterNode("tag", ":", "rating:1"), FilterNode("tag", "!=", "h"))),
    ),
    # Malformed queries (should never crash, treat as text or best-effort)
    ("", AndNode(())),
    ("    ", AndNode(())),
    ("unknownfield:test", TextNode("unknownfield:test")),
    ("(unbalanced", TextNode("unbalanced")),
    ("unbalanced)", AndNode((TextNode("unbalanced"), TextNode(")")))),
]


@pytest.mark.parametrize("query,expected", TABLE_TEST_CASES)
def test_search_parser_table(query: str, expected: Node) -> None:
    ast = parse_query(query)
    assert ast == expected
