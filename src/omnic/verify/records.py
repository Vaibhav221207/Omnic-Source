"""Write the results of `omnic verify`: findings.json, summary.json, report.html.

The records keep inputs in their tagged form, so replaying a finding runs
exactly the input that was recorded (docs/VERIFY.md "Records and replay").
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path

from omnic.errors import UsageError
from omnic.verify.compare import show

FORMAT = 3


def replay_command(findings_path: str, finding_id: str) -> str:
    quoted = f'"{findings_path}"' if " " in findings_path else findings_path
    return f"omnic verify --replay {quoted} --finding {finding_id}"


def _record_side(side: dict, folder: Path) -> dict:
    # Move the code and report together without pointing back at the old checkout.
    source = Path(side["file"])
    try:
        name = Path(os.path.relpath(source, folder)).as_posix()
    except ValueError:  # Different drives on Windows have no relative path.
        name = str(source)
    return {**side, "file": name}


def write(out: Path, summary: dict, findings: list[dict], shown_out: str, *,
          history: list[dict], timeout: float) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    findings_file = out / "findings.json"
    shown = f"{shown_out.rstrip('/').rstrip(chr(92))}/findings.json"
    for finding in findings:
        finding["replay"] = replay_command(shown, finding["id"])
    folder = findings_file.resolve().parent
    record = {"format": FORMAT, "left": _record_side(summary["left"], folder),
              "right": _record_side(summary["right"], folder),
              "contract": summary["contract"], "history": history,
              "timeout": timeout, "findings": findings}
    findings_file.write_text(json.dumps(record, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    summary_file = out / "summary.json"
    summary_file.write_text(json.dumps(summary, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    report_file = out / "report.html"
    report_file.write_text(report_html(summary, findings), encoding="utf-8")
    return {"findings": findings_file, "summary": summary_file, "report": report_file}


def read_findings(path: Path) -> dict:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise UsageError(f"cannot read findings {path}: {error}") from None
    if not isinstance(record, dict) or record.get("format") not in (1, 2, FORMAT):
        raise UsageError(f"unsupported findings format in {path}")
    # Version 1 already stored absolute paths. Never search the caller's folder.
    folder = path.resolve().parent
    for name in ("left", "right"):
        side = record.get(name)
        if not isinstance(side, dict) or not isinstance(side.get("file"), str) or not side["file"]:
            raise UsageError(f"missing {name} file in {path}")
        source = Path(side["file"])
        if record["format"] == 1 and not source.is_absolute():
            raise UsageError(f"expected an absolute {name} file in {path}")
        side["file"] = str(folder / source)
    return record


OUTCOME_TEXT = {
    "different": "Difference found",
    "same": "No difference in the inputs tried",
    "incomplete": "Incomplete: some inputs could not be compared faithfully",
}


def report_html(summary: dict, findings: list[dict]) -> str:
    view = {
        "summary": summary,
        "findings": [{**f, "left_show": show(f["left"]["result"]),
                      "right_show": show(f["right"]["result"])} for f in findings],
    }
    data = json.dumps(view, ensure_ascii=True).replace("</", "<\\/")
    left, right = summary["left"], summary["right"]
    counts = summary["inputs"]
    title = OUTCOME_TEXT[summary["outcome"]]
    return PAGE.format(
        title=html.escape(title),
        outcome=summary["outcome"],
        left=html.escape(f"{Path(left['file']).name} ({left['language']})"),
        right=html.escape(f"{Path(right['file']).name} ({right['language']})"),
        counts=html.escape(
            f"{counts['run']} inputs compared ({counts['given']} given, {counts['generated']} generated); "
            f"{summary['findings']} findings; {len(summary['incomplete'])} incomplete items"),
        data=data,
    )


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>omnic verify: {title}</title>
<style>
:root {{ --ink: #1d1d1b; --muted: #66645e; --line: #d9d6cf; --paper: #fbfaf7; --mark: #a33a12; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --ink: #ebe8e1; --muted: #a3a097; --line: #3b3a36; --paper: #1b1b19; --mark: #f08a55; }}
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 15px/1.45 system-ui, sans-serif; color: var(--ink); background: var(--paper); }}
header, main {{ max-width: 1100px; margin: 0 auto; padding: 16px 20px; }}
header {{ border-bottom: 1px solid var(--line); }}
h1 {{ font-size: 1.3rem; margin: 0 0 4px; }}
h1[data-outcome="different"], h1[data-outcome="incomplete"] {{ color: var(--mark); }}
h2 {{ font-size: 1.05rem; margin: 24px 0 8px; }}
.muted {{ color: var(--muted); }}
code, pre, .mono {{ font-family: ui-monospace, Consolas, monospace; font-size: 13px; }}
pre {{ white-space: pre-wrap; word-break: break-word; margin: 4px 0; padding: 8px; border: 1px solid var(--line); }}
.controls {{ display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0; }}
input, select, button {{ font: inherit; color: inherit; background: transparent; border: 1px solid var(--line); padding: 4px 8px; }}
button {{ cursor: pointer; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid var(--line); }}
tbody tr {{ cursor: pointer; }}
tbody tr[aria-selected="true"] {{ outline: 2px solid var(--mark); outline-offset: -2px; }}
.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
@media (max-width: 700px) {{ .two {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<header>
  <h1 data-outcome="{outcome}" id="outcome">{title}</h1>
  <div class="muted">Left: {left} &middot; Right: {right}</div>
  <div class="muted">{counts}</div>
</header>
<main>
  <h2>Findings</h2>
  <div class="controls">
    <input id="filter" type="search" placeholder="Filter by text in input, result or difference" size="44" aria-label="Filter findings">
    <select id="function" aria-label="Function"><option value="">All functions</option></select>
    <span class="muted" id="shown"></span>
  </div>
  <table>
    <thead><tr><th>Id</th><th>Function</th><th>Input</th><th>Left result</th><th>Right result</th><th>First difference</th></tr></thead>
    <tbody id="rows"></tbody>
  </table>
  <section id="detail" hidden>
    <h2 id="detail-title"></h2>
    <div>Input (as recorded, replayed exactly):</div>
    <pre id="detail-input" class="mono"></pre>
    <div class="two">
      <div><div>Left result</div><pre id="detail-left"></pre></div>
      <div><div>Right result</div><pre id="detail-right"></pre></div>
    </div>
    <div>Differences:</div>
    <table><thead><tr><th>Where</th><th>Left</th><th>Right</th><th>Why</th></tr></thead><tbody id="detail-diffs"></tbody></table>
    <div style="margin-top:12px">Replay this input (exit 7 while the difference is there, 0 once it is gone):</div>
    <pre id="detail-replay"></pre>
    <button id="copy" type="button">Copy replay command</button>
    <span class="muted" id="copied"></span>
    <div class="muted" id="detail-shrunk"></div>
  </section>
  <h2>Incomplete</h2>
  <div id="incomplete" class="muted"></div>
  <h2>Contract</h2>
  <pre id="contract"></pre>
</main>
<script type="application/json" id="omnic-data">{data}</script>
<script>
const data = JSON.parse(document.getElementById("omnic-data").textContent);
const rows = document.getElementById("rows");
const filter = document.getElementById("filter");
const fnSelect = document.getElementById("function");
const text = (s) => document.createTextNode(String(s));
const cell = (tr, s, mono) => {{ const td = document.createElement("td"); if (mono) td.className = "mono"; td.append(text(s)); tr.append(td); }};
const names = [...new Set(data.findings.map((f) => f.function.left))];
for (const name of names) {{ const o = document.createElement("option"); o.value = name; o.append(text(name)); fnSelect.append(o); }}
function haystack(f) {{
  return [f.id, f.function.left, f.function.right, JSON.stringify(f.input), f.left_show, f.right_show,
    f.left.text, f.right.text, ...f.differences.map((d) => d.path + " " + d.reason + " " + d.left + " " + d.right)].join(" ").toLowerCase();
}}
function render() {{
  const q = filter.value.trim().toLowerCase();
  const fn = fnSelect.value;
  rows.replaceChildren();
  let shown = 0;
  for (const f of data.findings) {{
    if (fn && f.function.left !== fn) continue;
    if (q && !haystack(f).includes(q)) continue;
    shown += 1;
    const tr = document.createElement("tr");
    tr.dataset.id = f.id;
    tr.tabIndex = 0;
    cell(tr, f.id); cell(tr, f.function.left === f.function.right ? f.function.left : f.function.left + " / " + f.function.right);
    cell(tr, JSON.stringify(f.input), true); cell(tr, f.left_show, true); cell(tr, f.right_show, true);
    const d = f.differences[0];
    cell(tr, d ? d.path + ": " + d.reason : "");
    tr.addEventListener("click", () => inspect(f.id));
    tr.addEventListener("keydown", (e) => {{ if (e.key === "Enter") inspect(f.id); }});
    rows.append(tr);
  }}
  document.getElementById("shown").textContent = shown + " of " + data.findings.length + " shown";
}}
function inspect(id) {{
  const f = data.findings.find((x) => x.id === id);
  if (!f) return;
  for (const tr of rows.children) tr.setAttribute("aria-selected", tr.dataset.id === id ? "true" : "false");
  document.getElementById("detail").hidden = false;
  document.getElementById("detail-title").textContent = f.id + ": " + f.function.left + " / " + f.function.right;
  document.getElementById("detail-input").textContent = JSON.stringify(f.input, null, 1);
  document.getElementById("detail-left").textContent = f.left.text;
  document.getElementById("detail-right").textContent = f.right.text;
  const body = document.getElementById("detail-diffs");
  body.replaceChildren();
  for (const d of f.differences) {{ const tr = document.createElement("tr"); cell(tr, d.path, true); cell(tr, d.left, true); cell(tr, d.right, true); cell(tr, d.reason); body.append(tr); }}
  document.getElementById("detail-replay").textContent = f.replay;
  document.getElementById("detail-shrunk").textContent = f.shrunk ? "Shrunk to the smallest input found (" + f.shrink_tries + " tries); original: " + JSON.stringify(f.original_input)
    : f.shrink_requested === false ? "Original input (shrinking off)."
    : "Not fully shrunk (stopped after " + f.shrink_tries + " tries); original: " + JSON.stringify(f.original_input);
  document.getElementById("copied").textContent = "";
  location.hash = id;
}}
document.getElementById("copy").addEventListener("click", async () => {{
  const command = document.getElementById("detail-replay").textContent;
  try {{ await navigator.clipboard.writeText(command); document.getElementById("copied").textContent = "Copied."; }}
  catch {{ document.getElementById("copied").textContent = "Select the command above and copy it."; }}
}});
filter.addEventListener("input", render);
fnSelect.addEventListener("change", render);
const inc = data.summary.incomplete;
document.getElementById("incomplete").textContent = inc.length ? "" : "Nothing: every input was compared faithfully.";
if (inc.length) {{
  const ul = document.createElement("ul");
  for (const item of inc) {{ const li = document.createElement("li"); li.append(text(item.function + ": " + item.reason + (item.input ? "  input " + JSON.stringify(item.input) : ""))); ul.append(li); }}
  document.getElementById("incomplete").append(ul);
}}
document.getElementById("contract").textContent = Object.keys(data.summary.contract).length ? JSON.stringify(data.summary.contract, null, 1) : "Strict (no opt-outs).";
render();
if (location.hash) inspect(location.hash.slice(1));
</script>
</body>
</html>
"""
