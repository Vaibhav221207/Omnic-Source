"""Write an offline named-case report without a customer-specific driver."""
from __future__ import annotations

import base64
import html
import json
import os
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory

from omnic.errors import UsageError


def _command(argv: list[str]) -> str:
    """A copyable command for PowerShell on Windows, or a POSIX shell."""
    if any("\0" in arg or any(0xD800 <= ord(c) <= 0xDFFF for c in arg) for arg in argv):
        return "This identifier cannot be passed through the shell; use replay_case with the original IDs."
    # Avoid control characters in copied text and PowerShell's smart quotation
    # marks / legacy native handling of literal double quotes in arguments.
    if (any(not arg.isprintable() for arg in argv) or
            (os.name == "nt" and any(c in arg for arg in argv for c in '"‘’‚‛“”„‟'))):
        data = base64.b64encode(json.dumps(argv[1:]).encode("ascii")).decode("ascii")
        return ('python -c "import base64,json,subprocess,sys;'
                "sys.exit(subprocess.call([sys.executable,'-m','omnic',"
                f"*json.loads(base64.b64decode('{data}'))]))\"")
    if os.name == "nt":
        return "omnic verify " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv[2:])
    return shlex.join(argv)


def _cell(value: object) -> str:
    return html.escape(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _issue_row(row: dict) -> str:
    group, key = html.escape(row["group"]), html.escape(row["id"])
    return (f'<tr data-group="{group}" data-case="{key}"><td>{group}</td><td>{key}</td>'
            f'<td>{html.escape(row["function"])}</td><td>{html.escape(row["status"])}</td>'
            f'<td><pre>{_cell(row["args"])}</pre></td><td><pre>{_cell(row["left"])}</pre></td>'
            f'<td><pre>{_cell(row["right"])}</pre></td><td><pre>{_cell(row["differences"])}</pre></td>'
            f'<td><pre>{_cell(row["incomplete"])}</pre></td>'
            f'<td><code>{html.escape(_command(row["replay_argv"]))}</code></td></tr>\n')


def _write_json(handle, data) -> None:
    """Use the C encoder per observation, not Python token writes or a file-sized string."""
    encode = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode
    if isinstance(data, dict):
        # Only incomplete_rows can be large. Preserve the public summary key order.
        header = {key: value for key, value in data.items() if key != "incomplete_rows"}
        handle.write(encode(header)[:-1] + ',"incomplete_rows":')
        rows = data["incomplete_rows"]
    else:
        rows = data
    handle.write("[")
    for number, row in enumerate(rows):
        if number:
            handle.write(",")
        handle.write(encode(row))
    handle.write("]}" if isinstance(data, dict) else "]")


def write_report(out: Path, rows: list[dict], manifest: Path, *,
                 replay_flags: tuple[str, ...] = (), summary_out: dict | None = None,
                 replay_base: tuple[str, ...] | None = None,
                 protected_inputs: tuple[Path, ...] = ()) -> dict[str, Path]:
    """Write reports. A direct case run supplies its CLI arguments after 'omnic verify'."""
    files = {name: out / filename for name, filename in (
        ("findings", "findings.json"), ("summary", "summary.json"), ("report", "report.html"))}
    try:
        manifest = manifest.resolve()
        inputs = {p.resolve(): "a referenced input" for p in protected_inputs}
        inputs[manifest] = "the input manifest" if replay_base is None else "the input cases file"
        for path in files.values():
            resolved, exists = path.resolve(), path.exists()
            for protected, label in inputs.items():
                if resolved == protected or (exists and protected.exists() and path.samefile(protected)):
                    raise UsageError(f"report output would overwrite {label}: {path}")
            if path.is_symlink() or (exists and not path.is_file()):
                raise UsageError(f"report output is not a regular file: {path}")
        out.mkdir(parents=True, exist_ok=True)
        findings: list[dict] = []
        unknown: list[dict] = []
        issues: list[dict] = []
        for row in rows:
            different = row["status"] == "different"
            incomplete = row["status"] == "incomplete" or bool(row["incomplete"])
            if not different and not incomplete:
                continue
            base = ((f"--manifest={manifest}", "--group=" + row["group"])
                    if replay_base is None else replay_base)
            item = dict(row, replay_argv=["omnic", "verify", *base, "--case=" + row["id"], *replay_flags])
            issues.append(item)
            if different:
                findings.append(item)
            if incomplete:
                unknown.append(item)
        verdict = "different" if findings else "incomplete" if unknown else "same"
        summary = dict(outcome=verdict, cases=len(rows), findings=len(findings),
                       incomplete=len(unknown), incomplete_rows=unknown)
        # Finish all content before replacing previous results; replacing an
        # output also avoids modifying a user file linked to the old report.
        with TemporaryDirectory(dir=out, prefix=".omnic-report-") as tmp:
            folder = Path(tmp)
            for name, data in (("findings", findings), ("summary", summary)):
                with (folder / files[name].name).open("w", encoding="utf-8", newline="\n") as handle:
                    _write_json(handle, data)
                    handle.write("\n")
            with (folder / files["report"].name).open(
                    "w", encoding="utf-8", errors="backslashreplace", newline="\n") as handle:
                handle.write('<!doctype html><html lang="en"><meta charset="utf-8">'
                             '<title>Omnic verification</title><h1>Omnic verification</h1>\n')
                handle.write(f'<p>Outcome: {verdict}. Cases: {len(rows)}. Differences: {len(findings)}. '
                             f'Incomplete: {len(unknown)}.</p>\n')
                handle.write('<table><thead><tr><th>Group</th><th>Case</th><th>Function</th><th>Status</th>'
                             '<th>Inputs</th><th>Left observation</th><th>Right observation</th>'
                             '<th>Differences</th><th>Incomplete evidence</th><th>Replay</th>'
                             '</tr></thead><tbody>\n')
                handle.writelines(_issue_row(row) for row in issues)
                handle.write('</tbody></table></html>\n')
            for path in files.values():
                (folder / path.name).replace(path)
    except (OSError, RuntimeError) as error:
        raise UsageError(f"cannot write verification report to {out}: {error}") from error
    if summary_out is not None:
        summary_out.update(summary)
    return files
