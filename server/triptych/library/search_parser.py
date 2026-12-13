from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

FIELDS = {
    "name",
    "tag",
    "group",
    "type",
    "ext",
    "in",
    "source",
    "size",
    "duration",
    "width",
    "height",
    "res",
    "aspect",
    "orientation",
    "taken",
    "modified",
    "created",
    "camera",
    "project",
    "inzip",
}

FLAGS = {
    "favorite",
    "important",
    "untagged",
    "image",
    "video",
    "zip",
    "pdf",
    "folder",
    "duplicate",
    "cloud",
    "cached",
    "synced",
    "local",
    "portrait",
    "landscape",
    "square",
}


@dataclass(frozen=True)
class Node:
    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class AndNode(Node):
    children: tuple[Node, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"type": "and", "children": [c.to_dict() for c in self.children]}


@dataclass(frozen=True)
class OrNode(Node):
    children: tuple[Node, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"type": "or", "children": [c.to_dict() for c in self.children]}


@dataclass(frozen=True)
class NotNode(Node):
    child: Node

    def to_dict(self) -> dict[str, Any]:
        return {"type": "not", "child": self.child.to_dict()}


@dataclass(frozen=True)
class FilterNode(Node):
    field: str
    op: str
    value: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": "filter", "field": self.field, "op": self.op, "value": self.value}


@dataclass(frozen=True)
class FlagNode(Node):
    name: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": "flag", "name": self.name}


@dataclass(frozen=True)
class TextNode(Node):
    text: str
    quoted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"type": "text", "text": self.text, "quoted": self.quoted}


# Tokenizer patterns
_TOKEN_RE = re.compile(
    r"""
    (?P<SPACE>\s+)
    |(?P<LPAREN>\()
    |(?P<RPAREN>\))
    |(?P<QUOTED>"(?:[^"\\]|\\.)*")
    |(?P<OP><=|>=|!=|:=|:|==|=|<|>|\bis\s+not\b|\bis\b)
    |(?P<WORD>[^\s()"]+)
""",
    re.VERBOSE | re.IGNORECASE,
)


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    start: int
    end: int


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    for match in _TOKEN_RE.finditer(text):
        kind = match.lastgroup
        if kind is None or kind == "SPACE":
            continue
        val = match.group()
        if kind == "QUOTED":
            # Strip quotes and unescape
            content = val[1:-1].replace(r"\"", '"').replace(r"\\", "\\")
            tokens.append(Token("QUOTED", content, match.start(), match.end()))
        elif kind == "OP":
            op_norm = re.sub(r"\s+", " ", val.lower())
            if op_norm == "==":
                op_norm = "="
            tokens.append(Token("OP", op_norm, match.start(), match.end()))
        else:
            tokens.append(Token(kind, val, match.start(), match.end()))
    return tokens


class Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = list(tokens)
        self.pos = 0

    def peek(self) -> Token | None:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return None

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> Node:
        if not self.tokens:
            return AndNode(())
        node = self.parse_or()
        # If any extra tokens remain (e.g. unmatched closing paren), treat as text
        extra: list[Node] = []
        while self.peek() is not None:
            extra.append(self.parse_term())
        if extra:
            children = [node] if not isinstance(node, AndNode) else list(node.children)
            children.extend(extra)
            return AndNode(tuple(children))
        return node

    def parse_or(self) -> Node:
        children: list[Node] = [self.parse_and()]
        while True:
            tok = self.peek()
            if tok and tok.kind == "WORD" and tok.value.upper() in ("OR", "|"):
                self.advance()
                children.append(self.parse_and())
            else:
                break
        if len(children) == 1:
            return children[0]
        return OrNode(tuple(children))

    def parse_and(self) -> Node:
        children: list[Node] = []
        while True:
            tok = self.peek()
            if tok is None or tok.kind == "RPAREN":
                break
            if tok.kind == "WORD" and tok.value.upper() in ("OR", "|"):
                break
            if tok.kind == "WORD" and tok.value.upper() == "AND":
                self.advance()
                continue
            child = self.parse_unary()
            children.append(child)
        if len(children) == 1:
            return children[0]
        return AndNode(tuple(children))

    def parse_unary(self) -> Node:
        tok = self.peek()
        if tok and tok.kind == "WORD":
            val = tok.value
            if val.upper() == "NOT":
                self.advance()
                return NotNode(self.parse_unary())
            if val.startswith(("-", "!")) and len(val) > 1:
                # e.g. -tag:beach or !tag:beach or -is:video
                prefix = val[0]
                rest = val[1:]
                sub_tokens = tokenize(rest)
                if sub_tokens:
                    self.tokens[self.pos : self.pos + 1] = sub_tokens
                    return NotNode(self.parse_unary())
                self.advance()
                return TextNode(prefix)
            if val in ("-", "!"):
                self.advance()
                return NotNode(self.parse_unary())
        return self.parse_primary()

    def parse_primary(self) -> Node:
        tok = self.peek()
        if tok and tok.kind == "LPAREN":
            self.advance()
            node = self.parse_or()
            peek = self.peek()
            if peek is not None and peek.kind == "RPAREN":
                self.advance()
            return node
        return self.parse_term()

    def parse_term(self) -> Node:
        tok = self.peek()
        if tok is None:
            return TextNode("")
        if tok.kind == "QUOTED":
            self.advance()
            return TextNode(tok.value, quoted=True)

        val = tok.value

        # Check if the word starts with a known field name followed by op e.g. "size>500MB" or "width>=3840"
        val_lower = val.lower()
        for field in FIELDS:
            for op in ("<=", ">=", "!=", ":=", ":", "=", "<", ">"):
                prefix = field + op
                if val_lower == prefix:
                    self.advance()
                    val_tok = self.peek()
                    if val_tok and val_tok.kind in ("WORD", "QUOTED"):
                        self.advance()
                        return FilterNode(field, op, val_tok.value)
                    return FilterNode(field, op, "")
                if val_lower.startswith(prefix) and len(val) > len(prefix):
                    self.advance()
                    rest = val[len(prefix) :]
                    return FilterNode(field, op, rest)

        # Check if word is flag "is:flag"
        if val.lower().startswith("is:") and len(val) > 3:
            flag_name = val[3:].lower()
            if flag_name in FLAGS:
                self.advance()
                return FlagNode(flag_name)

        # Check if current token is field or flag with subsequent operator tokens:
        # e.g. field [ws] op [ws] value
        if val.lower() in FIELDS and self.pos + 1 < len(self.tokens):
            next_tok = self.tokens[self.pos + 1]
            if next_tok.kind == "OP":
                field_name = val.lower()
                op_val = next_tok.value
                self.advance()  # consume field
                self.advance()  # consume op
                val_tok = self.peek()
                if val_tok and val_tok.kind in ("WORD", "QUOTED"):
                    self.advance()
                    # If field is tag, could be tag : rating : 1
                    full_val = val_tok.value
                    if field_name == "tag":
                        while self.peek() is not None:
                            p = self.peek()
                            if p and p.kind == "OP" and p.value == ":":
                                self.advance()
                                next_v = self.peek()
                                if next_v and next_v.kind in ("WORD", "QUOTED"):
                                    self.advance()
                                    full_val += ":" + next_v.value
                                else:
                                    break
                            else:
                                break
                    return FilterNode(field_name, op_val, full_val)
                return FilterNode(field_name, op_val, "")

        # Check if "is" [ws] ":" [ws] name
        if (
            val.lower() == "is"
            and self.pos + 2 < len(self.tokens)
            and self.tokens[self.pos + 1].kind == "OP"
            and self.tokens[self.pos + 1].value == ":"
        ):
            flag_tok = self.tokens[self.pos + 2]
            if flag_tok.kind == "WORD" and flag_tok.value.lower() in FLAGS:
                self.advance()
                self.advance()
                self.advance()
                return FlagNode(flag_tok.value.lower())

        self.advance()
        return TextNode(val)


def parse_query(query: str) -> Node:
    raw = query.strip()
    if not raw:
        return AndNode(())
    tokens = tokenize(raw)
    return Parser(tokens).parse()
