"""Read a `.poly` file into lines, headers, and inline tags.

This module knows the *shape* of a `.poly` file but nothing about any
language's grammar. The only language facts it uses are the names and comment
markers that the adapters declare.

A `.poly` file is made of regions:

* A line holding only `[name]` is a header. Everything below it, up to the
  next header, is one block in that language. `[auto]` switches back to
  automatic detection.
* Text before the first header (or below `[auto]`) is an "auto" region. There,
  a line may end with a tag such as `# py` or `// js` to state its language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from omnic.adapters import Registry

HEADER_PATTERN = re.compile(r"^\s*\[\s*([A-Za-z][A-Za-z0-9_+#.\-]*)\s*\]\s*$")
AUTO_HEADER = "auto"


@dataclass(frozen=True)
class Tag:
    language: str  # canonical adapter name
    alias: str  # as written, for example "py"
    marker: str  # the comment marker as written, for example "#" or "//"
    column: int  # 1-based column where the comment marker starts
    end_column: int  # 1-based column just past the tag


@dataclass(frozen=True)
class Line:
    number: int  # 1-based line number in the file
    raw: str  # the line exactly as written
    text: str  # the line with any inline tag removed
    tag: Tag | None = None
    is_blank: bool = False
    is_comment: bool = False  # holds only a comment


@dataclass(frozen=True)
class Header:
    line: int
    alias: str  # as written
    language: str | None  # canonical name; None for [auto] and unknown headers
    known: bool = True


@dataclass
class Region:
    header: Header | None  # None for text before the first header
    lines: list[Line] = field(default_factory=list)

    @property
    def language(self) -> str | None:
        return self.header.language if self.header else None

    @property
    def is_auto(self) -> bool:
        return self.header is None or (self.header.known and self.header.language is None)


@dataclass(frozen=True)
class Problem:
    """Something that stops a file from running, or a warning about it.

    kind: "syntax", "header", "tag", "unresolved", "runtime", "guess", or "value"
    (a warning that a value may not be what the user meant).
    """

    kind: str
    message: str
    line: int
    end_line: int | None = None
    column: int | None = None
    severity: str = "error"  # "error" or "warning"
    statement: int | None = None  # index into the plan's statements
    details: tuple[str, ...] = ()


@dataclass
class Source:
    file: str
    regions: list[Region]
    headers: list[Header]
    problems: list[Problem]
    line_count: int


class _TagScanner:
    """Find trailing language tags that are outside quoted text.

    It follows quotes well enough to ignore `// js` inside a string. State is
    carried from line to line for triple-quoted strings and backtick templates.
    """

    def __init__(self, registry: Registry) -> None:
        adapters = registry.taggable
        self._markers = sorted({adapter.tag_marker for adapter in adapters}, key=len, reverse=True)
        names = sorted(
            (name.lower() for adapter in adapters for name in adapter.all_names), key=len, reverse=True
        )
        self._tag = re.compile(
            r"\s*(?P<alias>" + "|".join(re.escape(name) for name in names) + r")\s*$",
            re.IGNORECASE,
        )
        self._registry = registry
        self._open: str | None = None  # the multi-line quote we are inside, if any

    @property
    def inside_string(self) -> bool:
        return self._open is not None

    def scan(self, raw: str) -> Tag | None:
        i = 0
        quote: str | None = self._open
        while i < len(raw):
            if quote is not None:
                if raw[i] == "\\":
                    i += 2
                    continue
                if raw.startswith(quote, i):
                    i += len(quote)
                    quote = None
                    continue
                i += 1
                continue
            for triple in ('"""', "'''"):
                if raw.startswith(triple, i):
                    quote = triple
                    break
            if quote is not None:
                i += 3
                continue
            if raw[i] in "\"'`":
                quote = raw[i]
                i += 1
                continue
            marker = next((m for m in self._markers if raw.startswith(m, i)), None)
            if marker is not None:
                match = self._tag.match(raw, i + len(marker))
                if match:
                    adapter = self._registry.get(match.group("alias"))
                    self._open = None
                    return Tag(
                        language=adapter.name,
                        alias=match.group("alias"),
                        marker=marker,
                        column=i + 1,
                        end_column=i + 1 + len(raw[i:].rstrip()),
                    )
                i += len(marker)
                continue
            i += 1
        # Ordinary quotes end with the line; triple quotes and backticks continue.
        self._open = quote if quote in ('"""', "'''", "`") else None
        return None


def parse_source(text: str, file: str, registry: Registry) -> Source:
    """Split `.poly` text into regions. Never raises for bad content."""
    if text.startswith("﻿"):
        text = text[1:]
    raw_lines = [line.rstrip("\r") for line in text.split("\n")]
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    comment_markers = tuple({adapter.tag_marker for adapter in registry.taggable})
    scanner = _TagScanner(registry)
    regions = [Region(header=None)]
    headers: list[Header] = []
    problems: list[Problem] = []

    for number, raw in enumerate(raw_lines, start=1):
        match = HEADER_PATTERN.match(raw)
        if match:
            alias = match.group(1)
            adapter = registry.find(alias)
            if alias.lower() == AUTO_HEADER:
                header = Header(number, alias, None)
            elif adapter is not None:
                header = Header(number, alias, adapter.name)
            else:
                header = Header(number, alias, None, known=False)
                supported = ", ".join(f"[{adapter.name}]" for adapter in registry)
                problems.append(Problem(
                    "header",
                    f"[{alias}] is not a language Omnic supports. Supported headers: "
                    f"{supported}, and [auto]. A line that holds only [name] is "
                    "always read as a header; if you meant it as code, write it "
                    "another way, for example `value = [name]`.",
                    line=number,
                ))
            headers.append(header)
            regions.append(Region(header=header))
            scanner = _TagScanner(registry)
            continue

        region = regions[-1]
        stripped = raw.strip()
        if not region.is_auto:
            region.lines.append(Line(number, raw, raw, is_blank=not stripped))
            continue
        started_inside_string = scanner.inside_string
        tag = scanner.scan(raw)
        code = raw[: tag.column - 1].rstrip() if tag else raw
        is_comment = (
            not started_inside_string
            and bool(stripped)
            and stripped.startswith(comment_markers)
            # A line holding only a tag is treated as a plain comment.
        )
        if is_comment:
            tag, code = None, raw
        region.lines.append(Line(
            number, raw, code, tag=tag, is_blank=not stripped, is_comment=is_comment,
        ))

    return Source(file=file, regions=regions, headers=headers, problems=problems,
                  line_count=len(raw_lines))
