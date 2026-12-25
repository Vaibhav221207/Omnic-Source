"""Present a plan: as JSON for tools and as text for people.

The JSON form is the documented `omnic.inspect/1` schema (docs/CLI_INTERFACE.md).
Omnic Studio depends on it. Add fields freely; never remove or repurpose one
without raising INTERFACE_VERSION.
"""

from __future__ import annotations

import platform
from typing import Any

from omnic import INTERFACE_VERSION, __version__
from omnic.adapters import Registry
from omnic.adapters.base import RuntimeStatus
from omnic.plan import Plan
from omnic.source import Problem

INSPECT_SCHEMA = f"omnic.inspect/{INTERFACE_VERSION}"
DOCTOR_SCHEMA = f"omnic.doctor/{INTERFACE_VERSION}"

METHOD_WORDS = {
    "header": "header",
    "tag": "inline tag",
    "syntax": "syntax",
    "names": "names",
    "pattern": "pattern",
    "classifier": "classifier",
    "guess": "guess",
    "predicted": "predicted",
    "failure": "other would fail",
    "equivalent": "same everywhere",
}


def language_json(registry: Registry, runtimes: dict[str, RuntimeStatus]) -> list[dict[str, Any]]:
    result = []
    for adapter in registry:
        status = runtimes[adapter.name]
        result.append({
            "name": adapter.name,
            "display_name": adapter.display_name,
            "aliases": list(adapter.aliases),
            "header": f"[{adapter.name}]",
            "tag": adapter.tag_example,
            "requirements": adapter.requirements,
            "persistent_state": adapter.persistent_state,
            "needs_build": adapter.needs_build,
            "detectable": adapter.detectable,
            "available": status.available,
            "version": status.version,
            "executable": status.executable,
            "problem": status.problem,
            "hint": status.hint,
        })
    return result


def problem_json(problem: Problem) -> dict[str, Any]:
    return {
        "kind": problem.kind,
        "severity": problem.severity,
        "message": problem.message,
        "line": problem.line,
        "end_line": problem.end_line or problem.line,
        "column": problem.column,
        "statement": problem.statement,
        "details": list(problem.details),
    }


def plan_json(plan: Plan, registry: Registry) -> dict[str, Any]:
    statements = []
    for statement in plan.statements:
        candidates = []
        # Unlabelled lines can only be detectable languages; listing the
        # header-only ones as "unchecked" there would only be noise.
        considered = registry.detectable if statement.region == "auto" else list(registry)
        for adapter in considered:
            analysis = statement.analyses.get(adapter.name)
            if analysis is not None and not analysis.syntax.ok and not analysis.syntax.relevant:
                continue  # plainly not meant as this language; listing it is noise
            if analysis is None and statement.region == "auto":
                continue  # not asked (the statement is tagged)
            if analysis is None:
                syntax, message = "unchecked", None
            elif analysis.syntax.ok:
                syntax, message = "ok", None
            else:
                syntax, message = "error", analysis.syntax.message
            candidates.append({
                "language": adapter.name,
                "syntax": syntax,
                "message": message,
                "possible": adapter.name in statement.candidates,
                "evidence": [
                    {"strength": item.strength, "reason": item.reason}
                    for item in (analysis.evidence if analysis else ())
                ],
            })
        statements.append({
            "index": statement.index,
            "start_line": statement.start_line,
            "end_line": statement.end_line,
            "region": statement.region,
            "header_line": statement.header_line,
            "tag_line": statement.tag_line,
            "language": statement.language,
            "method": statement.method,
            "status": statement.status,
            "explicit": statement.explicit,
            "candidates": candidates,
            "reasons": list(statement.reasons),
            "hints": list(statement.hints),
            "notes": list(statement.notes),
            "classifier_confidence": statement.classifier_confidence,
            "excerpt": statement.text.split("\n", 1)[0].strip()[:120],
        })
    tags = [
        {
            "line": line.number,
            "language": line.tag.language,
            "column": line.tag.column,
            "end_column": line.tag.end_column,
        }
        for region in plan.source.regions
        for line in region.lines
        if line.tag is not None
    ]
    return {
        "schema": INSPECT_SCHEMA,
        "omnic_version": __version__,
        "file": plan.file,
        "mode": "permissive" if plan.permissive else "strict",
        "runnable": plan.runnable,
        "line_count": plan.source.line_count,
        "languages": language_json(registry, plan.runtimes),
        "headers": [
            {"line": header.line, "alias": header.alias, "language": header.language,
             "known": header.known}
            for header in plan.headers
        ],
        "tags": tags,
        "statements": statements,
        "blocks": [
            {"index": block.index, "language": block.language,
             "start_line": block.start_line, "end_line": block.end_line,
             "statements": list(block.statements)}
            for block in plan.blocks
        ],
        "problems": [problem_json(problem) for problem in plan.problems],
    }


def problem_text(problem: Problem, file: str) -> str:
    label = {"warning": "warning", "info": "note"}.get(problem.severity, "error")
    lines = [f"{file}:{problem.line}: {label}: {problem.message}"]
    lines.extend(f"    - {detail}" for detail in problem.details)
    return "\n".join(lines)


def plan_text(plan: Plan, registry: Registry) -> str:
    out = [f"{plan.file}  ({'permissive' if plan.permissive else 'strict'} mode)", ""]
    if not plan.statements:
        out.append("  No code found.")
    for statement in plan.statements:
        where = (
            f"line {statement.start_line}"
            if statement.start_line == statement.end_line
            else f"lines {statement.start_line}-{statement.end_line}"
        )
        if statement.language:
            language = registry.get(statement.language).display_name
        else:
            language = "?"
        how = METHOD_WORDS.get(statement.method or "", statement.status)
        if statement.status == "guessed":
            how = "guess (permissive)"
        out.append(f"  {where:<14} {language:<11} {how:<18} {statement.text.split(chr(10), 1)[0].strip()[:60]}")
        for reason in [*statement.reasons, *statement.hints, *statement.notes]:
            out.append(f"      - {reason}")
    out.append("")
    if plan.problems:
        out.append("Problems:")
        out.extend("  " + problem_text(problem, plan.file).replace("\n", "\n  ") for problem in plan.problems)
        out.append("")
    if plan.runnable:
        out.append(f"Ready to run: {len(plan.blocks)} block(s). Nothing was executed by this inspection.")
    else:
        out.append("Not runnable yet. Nothing was executed.")
    return "\n".join(out)


def doctor_json(registry: Registry) -> dict[str, Any]:
    runtimes = {adapter.name: adapter.find_runtime() for adapter in registry}
    return {
        "schema": DOCTOR_SCHEMA,
        "omnic_version": __version__,
        "interface_version": INTERFACE_VERSION,
        "platform": f"{platform.system()} {platform.release()}",
        # Runtimes needed for every file; a header-only language's compiler
        # is reported in `languages` but does not make the check fail.
        "ok": all(runtimes[adapter.name].available for adapter in registry if adapter.detectable),
        "all_available": all(status.available for status in runtimes.values()),
        "languages": language_json(registry, runtimes),
    }


def doctor_text(report: dict[str, Any]) -> str:
    out = [f"Omnic {report['omnic_version']} on {report['platform']}", ""]
    for language in report["languages"]:
        if language["available"]:
            out.append(f"  [ok]      {language['display_name']} {language['version']}  ({language['executable']})")
        else:
            out.append(f"  [missing] {language['display_name']}: {language['problem']}")
            if language["hint"]:
                out.append(f"            {language['hint']}")
        out.append(f"            Needs: {language['requirements']}")
    out.append("")
    if report["all_available"]:
        out.append("All supported runtimes are available.")
    elif report["ok"]:
        out.append("Python and JavaScript are ready. Blocks in the missing languages cannot run "
                   "until their tools are installed.")
    else:
        out.append("Some runtimes are missing. Blocks in those languages cannot run, and "
                   "lines without a header cannot be checked.")
    return "\n".join(out)
