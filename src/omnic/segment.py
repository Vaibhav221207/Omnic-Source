"""Find statement boundaries in a `.poly` file.

Under a header, the whole region is one statement in the header's language.

In an auto region the language of each line is not known yet, so boundaries
are found by asking every adapter "is this text a complete statement?":

1. Start at a line and keep adding lines while some language says the text is
   incomplete (an open bracket, an `if` waiting for its body, ...).
2. Stop when some language accepts the text.
3. Indented lines that follow belong to the same statement.
4. A line no language accepts on its own (`else:`, `} else {`, `.then(...)`)
   is tried again joined to the statement before it.

No user code runs here. Adapters only parse text.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from omnic.adapters import Registry
from omnic.adapters.base import Analysis, LanguageAdapter
from omnic.source import Line, Problem, Region, Source, Tag


@dataclass
class Statement:
    index: int
    start_line: int
    end_line: int
    text: str  # code with inline tags removed; line N of text is file line start_line + N - 1
    region: str  # "header" or "auto"
    header_line: int | None = None
    tag: Tag | None = None
    tag_line: int | None = None
    # What each language's parser said. A language is missing when it was not
    # asked (the statement is tagged, or the runtime is not installed).
    analyses: dict[str, Analysis] = field(default_factory=dict)
    # Languages still possible. Detection narrows this list.
    candidates: list[str] = field(default_factory=list)
    language: str | None = None
    method: str | None = None  # header, tag, syntax, names, pattern, classifier, guess
    status: str = "unresolved"  # resolved, unresolved, guessed, error
    reasons: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    conflict: bool = False  # local evidence rules out every candidate
    classifier_confidence: float | None = None

    @property
    def explicit(self) -> bool:
        return self.method in ("header", "tag")


class Segmenter:
    def __init__(self, registry: Registry, available: dict[str, bool]) -> None:
        self._registry = registry
        self._available = available
        self._detectable = registry.detectable
        self._usable = [adapter for adapter in self._detectable if available[adapter.name]]
        self._cache: dict[tuple[str, str], Analysis] = {}
        self.statements: list[Statement] = []
        self.problems: list[Problem] = []

    def analyze(self, adapter: LanguageAdapter, text: str) -> Analysis:
        key = (adapter.name, text)
        if key not in self._cache:
            self._cache[key] = adapter.analyze(text)
        return self._cache[key]

    def run(self, source: Source) -> None:
        for region in source.regions:
            if region.header is not None and not region.header.known:
                continue  # already reported as an unknown header
            if region.is_auto:
                self._auto_region(region)
            else:
                self._header_region(region)

    # ----- header regions -------------------------------------------------------

    def _header_region(self, region: Region) -> None:
        code_lines = [line for line in region.lines if not line.is_blank]
        if not code_lines:
            return
        assert region.header is not None and region.header.language is not None
        first = region.lines.index(code_lines[0])
        last = region.lines.index(code_lines[-1])
        lines = region.lines[first : last + 1]
        adapter = self._registry.get(region.header.language)
        statement = Statement(
            index=len(self.statements),
            start_line=lines[0].number,
            end_line=lines[-1].number,
            text="\n".join(line.raw for line in lines),
            region="header",
            header_line=region.header.line,
            candidates=[adapter.name],
            language=adapter.name,
            method="header",
            status="resolved",
            reasons=[f"set by the [{region.header.alias}] header on line {region.header.line}"],
        )
        self.statements.append(statement)
        if not self._available[adapter.name]:
            return  # reported once per language by the plan
        analysis = self.analyze(adapter, statement.text)
        statement.analyses[adapter.name] = analysis
        if not analysis.syntax.ok:
            statement.status = "error"
            line = statement.start_line + (analysis.syntax.line or 1) - 1
            self.problems.append(Problem(
                "syntax",
                f"{adapter.display_name} syntax error: {analysis.syntax.message}",
                line=min(line, statement.end_line),
                column=analysis.syntax.column,
                statement=statement.index,
            ))

    # ----- auto regions ---------------------------------------------------------

    def _auto_region(self, region: Region) -> None:
        lines = region.lines
        if not any(not (line.is_blank or line.is_comment) for line in lines):
            return
        if len(self._usable) < len(self._detectable):
            return  # detection needs every detectable runtime; reported by the plan
        first_in_region = len(self.statements)
        starts: dict[int, int] = {}  # statement index -> index of its first line in `lines`
        i = 0
        while i < len(lines):
            if lines[i].is_blank:
                i += 1
                continue
            start = i
            if lines[i].is_comment:
                # A comment line, unless an adapter says a statement starts
                # here (CSS: `#header {`) and it really is one.
                claimed = self._claimed(lines, i)
                if claimed is None:
                    i += 1
                    continue
                outcome, end, analyses = claimed
            else:
                outcome, end, analyses = self._grow(lines, start, i + 1)
            if outcome != "ok" and len(self.statements) > first_in_region:
                # Perhaps this continues the previous statement (`else:` ...).
                previous = self.statements[-1]
                joined, joined_end, joined_analyses = self._grow(lines, starts[previous.index], i + 1)
                if joined == "ok":
                    self.statements.pop()
                    self.problems = [p for p in self.problems if p.statement != previous.index]
                    start = starts.pop(previous.index)
                    outcome, end, analyses = joined, joined_end, joined_analyses
            if outcome == "ok":
                accepted = [a for a in analyses.values() if a.syntax.ok]
                if all(analysis.empty for analysis in accepted):
                    # A comment that spans lines (such as /* ... */) and holds
                    # no code: skip it like any other comment.
                    i = end
                    continue
                end, analyses = self._absorb_indented(lines, start, end, analyses)
            statement = self._make_statement(lines[start:end], analyses, outcome)
            starts[statement.index] = start
            self.statements.append(statement)
            i = end

    def _claimed(self, lines: list[Line], start: int) -> tuple[str, int, dict[str, Analysis]] | None:
        """Try a comment-looking line as the start of a statement for adapters that claim it."""
        claimers = [adapter for adapter in self._usable if adapter.starts_statement(lines[start].text)]
        if not claimers:
            return None
        end = start + 1
        while True:
            text = "\n".join(line.text for line in lines[start:end])
            analyses = {adapter.name: self.analyze(adapter, text) for adapter in claimers}
            if any(analysis.syntax.ok for analysis in analyses.values()):
                return "ok", end, analyses
            if end < len(lines) and any(a.syntax.incomplete for a in analyses.values()):
                end += 1
                continue
            return None

    def _languages_for(self, chunk: list[Line]) -> tuple[list[LanguageAdapter], set[str]]:
        tagged = {line.tag.language for line in chunk if line.tag}
        if len(tagged) == 1:
            return [self._registry.get(next(iter(tagged)))], tagged
        return self._usable, tagged

    def _grow(
        self, lines: list[Line], start: int, end: int
    ) -> tuple[str, int, dict[str, Analysis]]:
        """Extend lines[start:end] until a language accepts it or none can."""
        while True:
            chunk = lines[start:end]
            adapters, tagged = self._languages_for(chunk)
            if len(tagged) > 1:
                return "tags", end, {}
            text = "\n".join(line.text for line in chunk)
            analyses = {adapter.name: self.analyze(adapter, text) for adapter in adapters}
            if any(analysis.syntax.ok for analysis in analyses.values()):
                return "ok", end, analyses
            if end < len(lines) and any(a.syntax.incomplete for a in analyses.values()):
                end += 1
                continue
            return "fail", end, analyses

    def _absorb_indented(
        self, lines: list[Line], start: int, end: int, analyses: dict[str, Analysis]
    ) -> tuple[int, dict[str, Analysis]]:
        """Indented lines after a complete statement are part of it."""
        while True:
            following = end
            while following < len(lines) and (
                lines[following].is_blank or lines[following].is_comment
            ):
                following += 1
            if following >= len(lines) or lines[following].text[:1] not in (" ", "\t"):
                return end, analyses
            outcome, new_end, new_analyses = self._grow(lines, start, following + 1)
            if outcome != "ok":
                return end, analyses
            end, analyses = new_end, new_analyses

    def _make_statement(
        self, chunk: list[Line], analyses: dict[str, Analysis], outcome: str
    ) -> Statement:
        # Trailing blank lines are not part of the statement.
        while len(chunk) > 1 and chunk[-1].is_blank:
            chunk = chunk[:-1]
        tag_line = next((line for line in chunk if line.tag), None)
        statement = Statement(
            index=len(self.statements),
            start_line=chunk[0].number,
            end_line=chunk[-1].number,
            text="\n".join(line.text for line in chunk),
            region="auto",
            tag=tag_line.tag if tag_line else None,
            tag_line=tag_line.number if tag_line else None,
            analyses=analyses,
        )
        where = (
            f"line {statement.start_line}"
            if statement.start_line == statement.end_line
            else f"lines {statement.start_line}-{statement.end_line}"
        )
        if outcome == "tags":
            statement.status = "error"
            self.problems.append(Problem(
                "tag",
                f"The statement on {where} carries tags for more than one language. "
                "Keep one tag per statement.",
                line=statement.start_line, end_line=statement.end_line,
                statement=statement.index,
            ))
            return statement
        statement.candidates = [name for name, a in analyses.items() if a.syntax.ok]
        if statement.candidates:
            return statement
        statement.status = "error"
        details = []
        first_error_line = statement.end_line
        # Leave out languages the text was plainly never meant as.
        shown = (
            {name: a for name, a in analyses.items() if a.syntax.claimed}
            or {name: a for name, a in analyses.items() if a.syntax.relevant}
            or analyses
        )
        for name, analysis in shown.items():
            display = self._registry.get(name).display_name
            line = statement.start_line + (analysis.syntax.line or 1) - 1
            line = min(line, statement.end_line)
            first_error_line = min(first_error_line, line)
            details.append(f"{display}: {analysis.syntax.message} (line {line})")
        if statement.tag is not None:
            display = self._registry.get(statement.tag.language).display_name
            message = f"The statement on {where} is tagged as {display} but is not valid {display}."
        else:
            names = " or ".join(self._registry.get(name).display_name for name in shown)
            message = f"The statement starting on line {statement.start_line} is not valid {names}."
        self.problems.append(Problem(
            "syntax", message,
            line=statement.start_line, end_line=statement.end_line,
            statement=statement.index, details=tuple(details),
        ))
        return statement
