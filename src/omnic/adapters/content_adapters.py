"""HTML and CSS: "content" languages.

A page is part of a website's program, so HTML and CSS can sit in a `.poly`
file next to the code. They are not run by an outside runtime. "Running" an
HTML or CSS block means:

1. Fill in its placeholders from `shared`:
       {{ title }}          the entry shared["title"], made safe for HTML
       {{ user.name }}      a nested entry: shared["user"]["name"]
       {{{ rows }}}         the entry as it is, with no escaping
       \\{{ not this }}      a backslash keeps the braces as written
2. Add the result to `shared["html"]` (or `shared["css"]`), after whatever
   earlier blocks of that kind put there.

Code in other languages then uses `shared["html"]`, for example to serve it.

Both languages are found without headers. HTML starts with a tag and runs
until every tag it opened is closed. CSS is a run of rules such as
`body { margin: 0; }`.
"""

from __future__ import annotations

import html
import json
import re
from html.parser import HTMLParser
from typing import Any

from omnic.adapters.base import (
    Analysis,
    BlockError,
    BlockRequest,
    BlockResult,
    LanguageAdapter,
    OutputSink,
    RuntimeStatus,
    SyntaxCheck,
    Worker,
    WorkerContext,
)

PLACEHOLDER = re.compile(r"(\\)?(\{\{\{|\{\{)\s*([A-Za-z0-9_.\-]+)\s*(\}\}\}|\}\})")


class RenderError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _lookup(store: dict[str, Any], path: str) -> Any:
    value: Any = store
    walked = "shared"
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise KeyError(f'{walked} has no entry "{part}"')
        walked += f'["{part}"]' if not part.isdigit() else f"[{part}]"
    return value


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    # Lists and records become JSON, which browser JavaScript can read as it
    # is. `</` is broken up so the text cannot end a <script> element early.
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def render(text: str, store: dict[str, Any], *, escape: bool, first_line: int) -> str:
    """Fill in the placeholders of `text` from the shared data."""

    def fill(match: re.Match[str]) -> str:
        backslash, opening, path, closing = match.groups()
        if backslash:
            return match.group(0)[1:]
        line = first_line + text.count("\n", 0, match.start())
        if len(opening) != len(closing):
            raise RenderError(f"The placeholder `{match.group(0)}` has uneven braces.", line)
        try:
            value = _lookup(store, path)
        except KeyError as error:
            raise RenderError(
                f"The placeholder `{match.group(0)}` cannot be filled: {error.args[0]}. "
                "Set it in an earlier block.", line) from None
        shown = _as_text(value)
        return html.escape(shown) if escape and len(opening) == 2 else shown

    return PLACEHOLDER.sub(fill, text)


class ContentWorker(Worker):
    """Renders blocks in-process and collects them under one shared key."""

    def __init__(self, key: str, display_name: str, escape: bool) -> None:
        self.key = key
        self.display_name = display_name
        self.escape = escape

    def run_block(self, request: BlockRequest, timeout: float, emit: OutputSink) -> BlockResult:
        store = dict(request.store)
        earlier = store.get(self.key, "")
        if not isinstance(earlier, str):
            return BlockResult(error=BlockError(
                "shared",
                f'shared["{self.key}"] must be text so {self.display_name} can be added to it, '
                f"but it is a {type(earlier).__name__}.",
                line=request.line,
            ))
        try:
            rendered = render(request.code, store, escape=self.escape, first_line=request.line)
        except RenderError as error:
            return BlockResult(error=BlockError("runtime", str(error), line=error.line))
        store[self.key] = f"{earlier}\n{rendered}" if earlier else rendered
        return BlockResult(store=store)

    def close(self) -> BlockError | None:
        return None


class _ContentAdapter(LanguageAdapter):
    tag_marker = None  # no inline tags: these blocks span many lines
    persistent_state = False
    needs_build = False
    escape = False

    def find_runtime(self) -> RuntimeStatus:
        return RuntimeStatus(True, executable="(built in)", version="1")

    def start_worker(self, context: WorkerContext) -> Worker:
        return ContentWorker(self.name, self.display_name, self.escape)


# ----- HTML ----------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
        "track", "wbr"}
# Elements whose end tag HTML lets you leave out when the next thing closes them.
OPTIONAL_END = {"p", "li", "dt", "dd", "td", "th", "tr", "tbody", "thead", "tfoot", "option",
                "optgroup", "colgroup", "caption"}


class _Structure(HTMLParser):
    """Tracks which elements are open, to tell where a piece of HTML ends."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.open: list[tuple[str, int]] = []  # (tag, line it opened on)
        self.problem: tuple[str, int] | None = None
        self.elements = 0

    def _fail(self, message: str) -> None:
        if self.problem is None:
            self.problem = (message, self.getpos()[0])

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.elements += 1
        if tag not in VOID:
            self.open.append((tag, self.getpos()[0]))

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        self.elements += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        names = [name for name, _ in self.open]
        if tag not in names:
            self._fail(f"</{tag}> closes a tag that is not open")
            return
        while self.open:
            name, _ = self.open.pop()
            if name == tag:
                return
            if name not in OPTIONAL_END:
                self._fail(f"</{tag}> comes before </{name}>")
                return

    def handle_data(self, data: str) -> None:
        if not self.open and data.strip():
            self._fail("text outside any tag")

    def handle_decl(self, decl: str) -> None:
        self.elements += 1


class HtmlAdapter(_ContentAdapter):
    name = "html"
    aliases = ("htm",)
    display_name = "HTML"
    escape = True
    requirements = (
        "Nothing to install. An HTML block fills its {{ placeholders }} from shared data and is "
        'added to shared["html"].'
    )

    def analyze(self, code: str) -> Analysis:
        if not code.lstrip().startswith("<"):
            return Analysis(SyntaxCheck(ok=False, message="HTML starts with a tag such as <p>", line=1,
                                        relevant=False))
        parser = _Structure()
        try:
            parser.feed(code)
        except Exception as error:  # html.parser is lenient; this is a last resort
            return Analysis(SyntaxCheck(ok=False, message=f"not HTML: {error}", line=1))
        if parser.problem is not None:
            message, line = parser.problem
            return Analysis(SyntaxCheck(ok=False, message=message, line=line, claimed=True))
        unfinished = parser.rawdata.strip()  # a tag or comment that has not ended yet
        if parser.open or unfinished:
            if parser.open:
                tag, line = parser.open[-1]
                message = f"<{tag}> opened on line {line} is never closed; add </{tag}>"
            else:
                line = code.count("\n") + 1
                message = "a tag or comment is not finished"
            return Analysis(SyntaxCheck(ok=False, incomplete=True, message=message, line=line,
                                        claimed=True))
        # Only comments: let it be skipped like any other comment.
        return Analysis(SyntaxCheck(ok=True), empty=parser.elements == 0)


# ----- CSS -----------------------------------------------------------------------

_SELECTOR = re.compile(r"^[A-Za-z0-9_\-\s.#:\[\]=\"'*>+~,()^$|%&]+$")
_AT_RULE_LINE = re.compile(r"^@[a-zA-Z-]+\b[^{};]*;$")
_DECLARATION = re.compile(r"^(--[\w-]+|[a-zA-Z-][\w-]*)\s*:\s*[^{};]+$")
_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_STARTS = re.compile(r"^#[A-Za-z_][\w-]*[^{]*(\{|,)\s*$|^#[A-Za-z_][\w-]*[^{]*\{.*\}\s*$")


# Element names a CSS rule may start with. A bare word that is not one of
# these (`class`, `try`, `else`, ...) is not treated as a selector, which
# keeps JavaScript such as `class Box {}` from being read as CSS.
ELEMENTS = frozenset("""
a abbr address article aside audio b blockquote body br button canvas caption cite code col
colgroup dd details dialog div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6
head header hr html i iframe img input label legend li link main mark menu nav ol optgroup option
p picture pre progress q section select small source span strong sub summary sup svg table tbody
td textarea tfoot th thead time title tr u ul video
""".split())


def _selector_ok(prelude: str, nested: bool = False) -> bool:
    prelude = prelude.strip()
    if not prelude or not _SELECTOR.match(prelude):
        return False
    if prelude.startswith("@"):
        return True
    # Brackets are only for :not(...), :nth-child(...), and attribute tests.
    without_functions = re.sub(r":[a-zA-Z-]+\([^()]*\)", "", prelude)
    without_attributes = re.sub(r"\[[^\[\]]*\]", "", without_functions)
    if re.search(r"[()=\"'\[\]]", without_attributes):
        return False
    for part in re.split(r"[\s>+~,]+", without_attributes):
        word = re.match(r"[A-Za-z][\w-]*", part)
        if word is None:
            if nested and re.fullmatch(r"\d+(\.\d+)?%", part):
                continue  # a keyframe step such as 50%
            continue
        name = word.group(0).lower()
        if name in ELEMENTS or "-" in name or (nested and name in ("from", "to")):
            continue
        return False
    return True


def looks_like_css(code: str) -> bool:
    """Cheap test: could this text be meant as CSS at all?"""
    first = next((line.strip() for line in _COMMENT.sub("", code).split("\n") if line.strip()), "")
    if not first or not (first.endswith(("{", ",", "}", ";")) or "{" in first):
        return False
    start = re.match(r"[.#@*\[:&]|([A-Za-z][\w-]*)", first)
    if start is None:
        return False
    return start.group(1) is None or start.group(1).lower() in ELEMENTS or "-" in start.group(1)


def check_css(code: str) -> SyntaxCheck:
    """Is `code` a run of complete CSS rules? Says where it stops being one."""
    if "/*" in _COMMENT.sub("", code):
        return SyntaxCheck(ok=False, incomplete=True, message="a /* comment is not closed",
                           line=code.count("\n") + 1)
    # Blank out comments, keeping line breaks so line numbers stay right.
    text = _COMMENT.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), code)
    # A placeholder stands for a value that is filled in later.
    text = PLACEHOLDER.sub("x", text)
    depth = 0
    opened_on: list[int] = []
    pending = ""  # text since the last ; { or }
    pending_line = 1
    rules = 0
    line = 1
    for char in text:
        if char == "\n":
            line += 1
        if char == "{":
            prelude = pending.strip()
            if not prelude:
                return SyntaxCheck(ok=False, message="`{` has no selector before it", line=line)
            if prelude.startswith("@"):
                if not re.match(r"^@[a-zA-Z-]+\b[^;]*$", prelude):
                    return SyntaxCheck(ok=False, message="not a CSS at-rule", line=pending_line)
            elif not _selector_ok(prelude, nested=depth > 0):
                return SyntaxCheck(ok=False, message=f"`{prelude[:40]}` is not a CSS selector",
                                   line=pending_line)
            depth += 1
            opened_on.append(pending_line)
            pending = ""
        elif char == "}":
            if depth == 0:
                return SyntaxCheck(ok=False, message="`}` closes nothing", line=line)
            last = pending.strip()
            if last and not _DECLARATION.match(last):
                return SyntaxCheck(ok=False, message=f"`{last[:40]}` is not a CSS declaration",
                                   line=pending_line)
            depth -= 1
            opened_on.pop()
            rules += 1
            pending = ""
        elif char == ";":
            statement = pending.strip()
            if depth == 0:
                if not _AT_RULE_LINE.match(statement + ";"):
                    return SyntaxCheck(ok=False, message="CSS outside a rule must be an @ rule",
                                       line=pending_line)
                rules += 1
            elif statement and not _DECLARATION.match(statement) and not statement.startswith("@"):
                return SyntaxCheck(ok=False, message=f"`{statement[:40]}` is not a CSS declaration",
                                   line=pending_line)
            pending = ""
        else:
            if not pending.strip() and not char.isspace():
                pending_line = line
            pending += char
    rest = pending.strip()
    if depth > 0:
        return SyntaxCheck(ok=False, incomplete=True,
                           message=f"the rule opened on line {opened_on[-1]} is never closed; add `}}`",
                           line=opened_on[-1])
    if rest:
        # A selector list may continue on the next line after a comma.
        last_line = rest.split("\n")[-1].strip()
        if last_line.endswith(",") and all(_selector_ok(part) for part in rest.split(",") if part.strip()):
            return SyntaxCheck(ok=False, incomplete=True, message="a selector list is not finished",
                               line=pending_line)
        return SyntaxCheck(ok=False, message=f"`{last_line[:40]}` is not CSS", line=pending_line)
    if rules == 0:
        return SyntaxCheck(ok=True)  # only comments
    return SyntaxCheck(ok=True)


class CssAdapter(_ContentAdapter):
    name = "css"
    aliases = ()
    display_name = "CSS"
    requirements = (
        'Nothing to install. A CSS block is added to shared["css"]; {{ placeholders }} are filled '
        "from shared data."
    )

    def analyze(self, code: str) -> Analysis:
        check = check_css(code)
        if not check.ok:
            likely = looks_like_css(code)
            check = SyntaxCheck(ok=False, incomplete=check.incomplete, message=check.message,
                                line=check.line, relevant=likely, claimed=likely)
            return Analysis(check)
        empty = not _COMMENT.sub("", code).strip()
        return Analysis(check, empty=empty)

    def starts_statement(self, line: str) -> bool:
        # `#header {` is a CSS rule, although `#` also starts a Python comment.
        return bool(CSS_STARTS.match(line.strip()))
