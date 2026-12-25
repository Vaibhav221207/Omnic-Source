"""Turn `.poly` text into a plan: statements, blocks, and problems.

Building a plan never runs user code. `omnic inspect` prints the plan;
`omnic run` executes it only when it has no errors.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from omnic.adapters import Registry
from omnic.adapters.base import RuntimeStatus
from omnic.classifier import Classifier
from omnic.detect import detect
from omnic.segment import Segmenter, Statement
from omnic.source import Header, Problem, Source, parse_source


@dataclass(frozen=True)
class Block:
    """Consecutive statements in one language, sent to a worker in one piece."""

    index: int
    language: str
    start_line: int
    end_line: int
    code: str  # line N of code is file line start_line + N - 1
    statements: tuple[int, ...]


@dataclass
class Plan:
    file: str
    permissive: bool
    source: Source
    runtimes: dict[str, RuntimeStatus]
    statements: list[Statement]
    blocks: list[Block] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def headers(self) -> list[Header]:
        return self.source.headers

    @property
    def errors(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.severity == "error"]

    @property
    def warnings(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.severity == "warning"]

    @property
    def notices(self) -> list[Problem]:
        """Things to know that do not stop the run, such as predicted languages."""
        return [problem for problem in self.problems if problem.severity == "info"]

    @property
    def runnable(self) -> bool:
        return not self.errors

    @property
    def missing_runtime(self) -> bool:
        return any(problem.kind == "runtime" for problem in self.errors)


def _where(statement: Statement) -> str:
    if statement.start_line == statement.end_line:
        return f"Line {statement.start_line}"
    return f"Lines {statement.start_line}-{statement.end_line}"


def _runtime_problems(plan: Plan, registry: Registry) -> None:
    missing = [adapter for adapter in registry if not plan.runtimes[adapter.name].available]
    if not missing:
        return
    for adapter in missing:
        status = plan.runtimes[adapter.name]
        explanation = " ".join(part for part in (status.problem, status.hint) if part)
        for region in plan.source.regions:
            if region.header is not None and region.header.language == adapter.name:
                plan.problems.append(Problem(
                    "runtime",
                    f"This {adapter.display_name} block cannot run. {explanation}",
                    line=region.header.line,
                ))
    missing = [adapter for adapter in missing if adapter.detectable]
    if not missing:
        return
    names = ", ".join(adapter.display_name for adapter in missing)
    for region in plan.source.regions:
        code = [line for line in region.lines if not (line.is_blank or line.is_comment)]
        if region.is_auto and code:
            details = tuple(
                " ".join(part for part in (
                    f"{adapter.display_name}:",
                    plan.runtimes[adapter.name].problem,
                    plan.runtimes[adapter.name].hint,
                ) if part)
                for adapter in missing
            )
            plan.problems.append(Problem(
                "runtime",
                f"Lines without a header need every supported runtime so their language "
                f"can be checked, and {names} is not available. Install it, or put a header "
                "such as [python] above this code.",
                line=code[0].number, end_line=code[-1].number, details=details,
            ))


def _unresolved_problems(plan: Plan, registry: Registry) -> None:
    tags = " or ".join(f"`{adapter.tag_example}`" for adapter in registry.taggable)
    headers = " or ".join(f"[{adapter.name}]" for adapter in registry.taggable)
    for statement in plan.statements:
        if statement.status == "unresolved":
            names = " or ".join(
                registry.get(language).display_name for language in statement.candidates
            )
            plan.problems.append(Problem(
                "unresolved",
                f"{_where(statement)} could be {names}, and Omnic will not guess. "
                f"End the line with a tag ({tags}) or put a header ({headers}) above it.",
                line=statement.start_line, end_line=statement.end_line,
                statement=statement.index,
                details=tuple([*statement.reasons, *statement.notes]),
            ))
        elif statement.method == "predicted":
            language = registry.get(statement.language).display_name  # type: ignore[arg-type]
            plan.problems.append(Problem(
                "predicted",
                f"{_where(statement)} was predicted to be {language} from nearby code. "
                f"Add a tag ({tags}) if that is wrong.",
                line=statement.start_line, end_line=statement.end_line,
                severity="info", statement=statement.index,
                details=tuple([*statement.reasons, *statement.notes]),
            ))
        elif statement.status == "guessed":
            plan.problems.append(Problem(
                "guess",
                f"{_where(statement)}: {statement.reasons[-1]} (permissive mode). "
                "Add a tag or header to make the choice explicit.",
                line=statement.start_line, end_line=statement.end_line,
                severity="warning", statement=statement.index,
                details=tuple([*statement.reasons[:-1], *statement.notes]),
            ))


def _value_warnings(plan: Plan, registry: Registry) -> None:
    """Warn when a statement means something the user may not expect in the
    language chosen for it, for example a whole number too big to be exact."""
    for statement in plan.statements:
        if statement.language is None or statement.status == "error":
            continue
        analysis = statement.analyses.get(statement.language)
        if analysis is None or not analysis.syntax.ok:
            continue
        language = registry.get(statement.language).display_name
        for warning in analysis.warnings:
            plan.problems.append(Problem(
                "value", f"{_where(statement)} ({language}): {warning}",
                line=statement.start_line, end_line=statement.end_line,
                severity="warning", statement=statement.index,
            ))


def _build_blocks(plan: Plan) -> None:
    lines_by_number = {
        line.number: line for region in plan.source.regions for line in region.lines
    }
    groups: list[list[Statement]] = []
    for statement in plan.statements:
        if statement.language is None or statement.status == "error":
            continue
        previous = groups[-1][-1] if groups else None
        joinable = (
            previous is not None
            and previous.region == "auto"
            and statement.region == "auto"
            and previous.language == statement.language
            # Do not join across a header: a header starts a new block.
            and not any(
                previous.end_line < header.line < statement.start_line
                for header in plan.source.headers
            )
        )
        if joinable:
            groups[-1].append(statement)
        else:
            groups.append([statement])
    for group in groups:
        start, end = group[0].start_line, group[-1].end_line
        if group[0].region == "header":
            code = group[0].text
        else:
            owned = {
                number
                for statement in group
                for number in range(statement.start_line, statement.end_line + 1)
            }
            # Lines between statements (blank lines, comments in another
            # language's style) become empty so line numbers stay true.
            code = "\n".join(
                lines_by_number[number].text if number in owned else ""
                for number in range(start, end + 1)
            )
        plan.blocks.append(Block(
            index=len(plan.blocks),
            language=group[0].language or "",
            start_line=start,
            end_line=end,
            code=code,
            statements=tuple(statement.index for statement in group),
        ))


def build_plan(
    text: str,
    file: str,
    registry: Registry,
    *,
    permissive: bool = False,
    classifier: Classifier | None = None,
    predict: bool = True,
) -> Plan:
    source = parse_source(text, file, registry)
    runtimes = {adapter.name: adapter.find_runtime() for adapter in registry}
    segmenter = Segmenter(registry, {name: status.available for name, status in runtimes.items()})
    segmenter.run(source)
    plan = Plan(
        file=file,
        permissive=permissive,
        source=source,
        runtimes=runtimes,
        statements=segmenter.statements,
        problems=[*source.problems, *segmenter.problems],
    )
    _runtime_problems(plan, registry)
    detect(plan.statements, registry, permissive=permissive, classifier=classifier, predict=predict)
    _unresolved_problems(plan, registry)
    _value_warnings(plan, registry)
    rank = {"error": 0, "warning": 1, "info": 2}
    plan.problems.sort(key=lambda problem: (problem.line, rank.get(problem.severity, 3)))
    _build_blocks(plan)
    return plan
