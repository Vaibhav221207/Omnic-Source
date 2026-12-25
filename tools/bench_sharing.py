"""Benchmark: how fast can Python and JavaScript use the same value?

Run it with `python dev.py bench` (add `--quick` for a short run, `--json FILE`
to save the numbers). It needs only Python and Node.js and never uses the network.

Every method gets the same three jobs, and each run is checked for the right
answer. A fast but wrong method is reported as WRONG, never as a good time.

  1. ACCESS      JavaScript adds 1 to a value that Python owns, N times in a row.
                 Result: microseconds per read+write.
  2. BOUNDARIES  Python and JavaScript take turns adding 1, K times.
                 Result: microseconds per hand-over between the two languages.
  3. BIG VALUE   Like 2, but the value is a list of S numbers.
                 Result: microseconds per hand-over (shows what copying costs).

Methods:
  native JavaScript         one variable, no crossing: the floor nobody can beat
  hand-written glue         what you write without omnic: a child process and
                            one JSON line per message, over a pipe
  omnic call channel        `await python.get()`: every access is a message
  omnic shared[...]         today's explicit sharing: copied at block boundaries
  omnic automatic           plain variables across blocks; NOT BUILT YET, so the
                            row says so. It fills itself in once the feature
                            works, because the probe below starts to pass.

Numbers are for one machine and one moment; compare rows within one run.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node") or "node"

# When automatic sharing exists, put the flag it needs here (for example
# ["--sharing", "automatic"]). The probe decides whether the rows run.
AUTOMATIC_ARGS: list[str] = []


# --------------------------------------------------------------------------
# Running omnic programs
# --------------------------------------------------------------------------

def omnic_run(text: str, args: list[str] | None = None) -> tuple[float, str]:
    """Run a .poly program with this source tree. Returns (seconds, stdout)."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bench.poly"
        path.write_text(text, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        start = time.perf_counter()
        done = subprocess.run(
            [sys.executable, "-m", "omnic", "run", str(path), *(args or [])],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=folder, timeout=300,
        )
        seconds = time.perf_counter() - start
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[-300:] or f"exit {done.returncode}")
    return seconds, done.stdout


def tag(stdout: str, name: str) -> float | None:
    """Find `NAME number` in the output. The CLI prefixes each line with `[language] `."""
    for line in stdout.splitlines():
        if line.startswith("[") and "] " in line:
            line = line.split("] ", 1)[1]
        if line.startswith(name + " "):
            return float(line.split()[1])
    return None


def automatic_available() -> bool:
    """Does a plain variable cross from Python to JavaScript yet?"""
    try:
        _, out = omnic_run("[python]\nx = 1\n\n[javascript]\nconsole.log(x);\n", AUTOMATIC_ARGS)
    except Exception:
        return False
    lines = out.strip().splitlines()
    last = lines[-1] if lines else ""
    if last.startswith("[") and "] " in last:  # the CLI prefixes lines with `[language] `
        last = last.split("] ", 1)[1]
    return last.strip() == "1"


# --------------------------------------------------------------------------
# Programs. Placeholders: @N@ count, @S@ list size.
# --------------------------------------------------------------------------

def fill(text: str, **values: int) -> str:
    for key, value in values.items():
        text = text.replace(f"@{key}@", str(value))
    return text


ACCESS_SHARED = """\
[python]
shared["x"] = 0

[javascript]
const t0 = performance.now();
for (let i = 0; i < @N@; i++) { shared.x = shared.x + 1; }
console.log("US", ((performance.now() - t0) * 1000 / @N@).toFixed(3));

[python]
print("FINAL", shared["x"])
"""

ACCESS_CALLS = """\
[python]
x = 0
def get():
    return x
def put(v):
    global x
    x = v

[javascript]
const t0 = performance.now();
for (let i = 0; i < @N@; i++) { const v = await python.get(); await python.put(v + 1); }
console.log("US", ((performance.now() - t0) * 1000 / @N@).toFixed(3));

[python]
print("FINAL", x)
"""

ACCESS_AUTOMATIC = """\
[python]
x = 0

[javascript]
const t0 = performance.now();
for (let i = 0; i < @N@; i++) { x = x + 1; }
console.log("US", ((performance.now() - t0) * 1000 / @N@).toFixed(3));

[python]
print("FINAL", x)
"""


def turns_program(kind: str, turns: int, size: int = 0) -> str:
    """A program whose blocks alternate JavaScript, Python, ... each adding 1.

    `kind` is "shared" or "automatic". With size > 0 the value is a list and
    the +1 goes to its first item. The final Python block prints the result.
    """
    shared = kind == "shared"
    value_py = 'shared["x"]' if shared else "x"
    value_js = "shared.x" if shared else "x"
    start = f"list(range({size}))" if size else "0"
    py_add = f"{value_py}[0] += 1" if size else f"{value_py} += 1"
    js_add = f"{value_js}[0] += 1;" if size else f"{value_js} += 1;"
    parts = [f"[python]\n{value_py} = {start}\n"]
    for i in range(turns):
        parts.append(f"[javascript]\n{js_add}\n" if i % 2 == 0 else f"[python]\n{py_add}\n")
    final = f"{value_py}[0]" if size else value_py
    parts.append(f'[python]\nprint("FINAL", {final})\n')
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Hand-written glue: the program you would write without omnic
# --------------------------------------------------------------------------

GLUE_RPC_JS = r"""
const readline = require('readline');
const rl = readline.createInterface({ input: process.stdin });
const lines = []; let wake = null;
rl.on('line', (l) => { lines.push(l); if (wake) { const w = wake; wake = null; w(); } });
async function rpc(msg) {
  process.stdout.write(JSON.stringify(msg) + '\n');
  while (!lines.length) await new Promise((r) => { wake = r; });
  return JSON.parse(lines.shift());
}
(async () => {
  const N = Number(process.argv[2]);
  const t0 = performance.now();
  for (let i = 0; i < N; i++) { const v = (await rpc({ op: 'get' })).v; await rpc({ op: 'put', v: v + 1 }); }
  process.stdout.write(JSON.stringify({ op: 'done', us: (performance.now() - t0) * 1000 / N }) + '\n');
  rl.close();
})();
"""

GLUE_ECHO_JS = r"""
const readline = require('readline');
const rl = readline.createInterface({ input: process.stdin });
rl.on('line', (line) => {
  const m = JSON.parse(line);
  if (Array.isArray(m.v)) m.v[0] += 1; else m.v += 1;
  process.stdout.write(JSON.stringify(m) + '\n');
});
"""

FLOOR_JS = """
const N = Number(process.argv[2]);
let x = 0;
const t0 = performance.now();
for (let i = 0; i < N; i++) { x = x + 1; }
console.log(((performance.now() - t0) * 1000 / N).toFixed(4), x);
"""


def spawn_node(script: str, *args: str) -> tuple[subprocess.Popen, tempfile.TemporaryDirectory]:
    folder = tempfile.TemporaryDirectory()
    path = Path(folder.name) / "glue.js"
    path.write_text(script, encoding="utf-8")
    child = subprocess.Popen([NODE, str(path), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, encoding="utf-8")
    return child, folder


def glue_access(n: int) -> tuple[float, bool]:
    child, folder = spawn_node(GLUE_RPC_JS, str(n))
    x = 0
    us = None
    with folder:
        while True:
            msg = json.loads(child.stdout.readline())
            if msg["op"] == "done":
                us = msg["us"]
                break
            reply = {"v": x} if msg["op"] == "get" else {"ok": 1}
            if msg["op"] == "put":
                x = msg["v"]
            child.stdin.write(json.dumps(reply) + "\n")
            child.stdin.flush()
        child.stdin.close()
        child.wait(timeout=30)
    return us, x == n


def glue_turns(turns: int, size: int = 0) -> tuple[float, bool]:
    """Python and a Node child take turns; the whole value travels each time."""
    child, folder = spawn_node(GLUE_ECHO_JS)
    value: object = list(range(size)) if size else 0
    with folder:
        probe: object = list(range(size)) if size else 0
        for _ in range(2 if size else 20):  # warm-up round trips, not timed, not counted
            child.stdin.write(json.dumps({"v": probe}) + "\n")
            child.stdin.flush()
            child.stdout.readline()
        start = time.perf_counter()
        for _ in range(turns // 2):  # one round trip = two hand-overs, two +1
            child.stdin.write(json.dumps({"v": value}) + "\n")
            child.stdin.flush()
            value = json.loads(child.stdout.readline())["v"]
            if size:
                value[0] += 1
            else:
                value += 1
        seconds = time.perf_counter() - start
        child.stdin.close()
        child.wait(timeout=30)
    final = value[0] if size else value
    return seconds * 1e6 / ((turns // 2) * 2), final == (turns // 2) * 2


GLUE_TCP_JS = r"""
const net = require('net');
const port = Number(process.argv[2]), N = Number(process.argv[3]);
const sock = net.connect(port, '127.0.0.1');
sock.setNoDelay(true);
let buffer = '', waiting = null;
sock.on('data', (chunk) => {
  buffer += chunk;
  let i;
  while ((i = buffer.indexOf('\n')) >= 0 && waiting) {
    const line = buffer.slice(0, i); buffer = buffer.slice(i + 1);
    const w = waiting; waiting = null; w(JSON.parse(line));
  }
});
const rpc = (msg) => new Promise((resolve) => { waiting = resolve; sock.write(JSON.stringify(msg) + '\n'); });
(async () => {
  const t0 = performance.now();
  for (let i = 0; i < N; i++) { const v = (await rpc({ op: 'get' })).v; await rpc({ op: 'put', v: v + 1 }); }
  sock.write(JSON.stringify({ op: 'done', us: (performance.now() - t0) * 1000 / N }) + '\n');
  sock.end();
})();
"""

GLUE_HTTP_JS = r"""
const port = Number(process.argv[2]), N = Number(process.argv[3]);
const post = async (msg) => (await fetch(`http://127.0.0.1:${port}/`, {
  method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(msg) })).json();
(async () => {
  const t0 = performance.now();
  for (let i = 0; i < N; i++) { const v = (await post({ op: 'get' })).v; await post({ op: 'put', v: v + 1 }); }
  await post({ op: 'done', us: (performance.now() - t0) * 1000 / N });
  process.exit(0);
})();
"""


def glue_tcp_access(n: int) -> tuple[float, bool]:
    """Python listens on a local socket; Node connects and sends one JSON line per message."""
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    child, folder = spawn_node(GLUE_TCP_JS, str(server.getsockname()[1]), str(n))
    with folder:
        conn, _ = server.accept()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        stream = conn.makefile("rw", encoding="utf-8", newline="\n")
        x, us = 0, None
        while True:
            msg = json.loads(stream.readline())
            if msg["op"] == "done":
                us = msg["us"]
                break
            reply = {"v": x} if msg["op"] == "get" else {"ok": 1}
            if msg["op"] == "put":
                x = msg["v"]
            stream.write(json.dumps(reply) + "\n")
            stream.flush()
        stream.close()  # the stream holds the socket open until it is closed too
        conn.close()
        server.close()
        child.stdin.close()
        child.wait(timeout=30)
    return us, x == n


def glue_http_access(n: int) -> tuple[float, bool]:
    """A small Python web service; Node calls it with fetch (the usual recipe)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = {"x": 0, "us": None}
    finished = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep the connection open between calls

        def do_POST(self) -> None:
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if msg["op"] == "put":
                state["x"] = msg["v"]
            reply = {"v": state["x"]} if msg["op"] == "get" else {"ok": 1}
            if msg["op"] == "done":
                state["us"] = msg["us"]
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if msg["op"] == "done":
                finished.set()

        def log_message(self, *args) -> None:
            pass

    class QuietServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address) -> None:
            pass  # Node drops its kept-alive connection on exit; that is not an error here

    server = QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    child, folder = spawn_node(GLUE_HTTP_JS, str(server.server_address[1]), str(n))
    with folder:
        finished.wait(timeout=120)
        child.stdin.close()
        child.wait(timeout=30)
        server.shutdown()
        server.server_close()
    return state["us"], state["x"] == n


def floor(n: int) -> float:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "floor.js"
        path.write_text(FLOOR_JS, encoding="utf-8")
        done = subprocess.run([NODE, str(path), str(n)], capture_output=True, text=True, timeout=60)
    return float(done.stdout.split()[0]) if done.returncode == 0 else float("nan")


# --------------------------------------------------------------------------
# Measuring
# --------------------------------------------------------------------------

def one(label: str, repeats: int, run) -> dict:
    """Repeat a measurement. run() returns (microseconds, correct)."""
    values, correct, error = [], True, None
    for _ in range(repeats):
        try:
            us, ok = run()
        except Exception as problem:  # report it, do not hide it
            error = str(problem).replace("\n", " ")[:160]
            break
        values.append(us)
        correct = correct and ok
    if error or not values:
        return {"method": label, "median_us": None, "min_us": None, "correct": False, "note": error or "no result"}
    return {"method": label, "median_us": statistics.median(values), "min_us": min(values),
            "correct": correct, "note": "" if correct else "WRONG ANSWER"}


def omnic_access(template: str, n: int, args: list[str] | None = None):
    def run() -> tuple[float, bool]:
        _, out = omnic_run(fill(template, N=n), args)
        us = tag(out, "US")
        if us is None:
            raise RuntimeError("no timing line in the output: " + out.strip()[-120:])
        return us, tag(out, "FINAL") == n
    return run


def omnic_turns(kind: str, high: int, size: int, args: list[str] | None = None):
    """Hand-over cost from the wall-clock difference between a long and a short program."""
    low = 2

    def run() -> tuple[float, bool]:
        wall_low, _ = omnic_run(turns_program(kind, low, size), args)
        wall_high, out = omnic_run(turns_program(kind, high, size), args)
        return (wall_high - wall_low) * 1e6 / (high - low), tag(out, "FINAL") == high
    return run


def not_built() -> dict:
    return {"method": "omnic automatic variables", "median_us": None, "min_us": None,
            "correct": None, "note": "not built yet"}


def show(title: str, unit: str, rows: list[dict]) -> None:
    print(f"\n{title}\n  ({unit})")
    for row in rows:
        if row["median_us"] is None:
            value = row["note"] or "no result"
            print(f"  {row['method']:<34} {value}")
        else:
            note = f"  {row['note']}" if row["note"] else ""
            print(f"  {row['method']:<34} {row['median_us']:>12,.2f}   (best {row['min_us']:,.2f}){note}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Benchmark sharing a value between Python and JavaScript.")
    parser.add_argument("--quick", action="store_true", help="fewer repeats and smaller sizes")
    parser.add_argument("--json", metavar="FILE", help="also save the numbers to this file")
    options = parser.parse_args(argv)

    repeats, n, turns, big_turns, size = (2, 300, 200, 10, 20_000) if options.quick else (5, 1000, 1000, 22, 100_000)
    auto = automatic_available()

    versions = subprocess.run([NODE, "--version"], capture_output=True, text=True).stdout.strip()
    print(f"Omnic sharing benchmark   Python {sys.version.split()[0]}, Node {versions}, "
          f"{repeats} repeats, median shown")
    print("automatic variables:", "available" if auto else "not built yet (rows are skipped)")

    report: dict[str, object] = {"python": sys.version.split()[0], "node": versions, "repeats": repeats}

    floor_us = floor(n * 100)
    access = [
        {"method": "native JavaScript (the floor)", "median_us": floor_us, "min_us": floor_us,
         "correct": True, "note": ""},
        one("hand-written glue (JSON pipe)", repeats, lambda: glue_access(n)),
        one("hand-written glue (TCP socket)", repeats, lambda: glue_tcp_access(n)),
        one("hand-written glue (local HTTP)", repeats, lambda: glue_http_access(n)),
        one("omnic call channel", repeats, omnic_access(ACCESS_CALLS, n)),
        one("omnic shared[...]", repeats, omnic_access(ACCESS_SHARED, n)),
        one("omnic automatic variables", repeats, omnic_access(ACCESS_AUTOMATIC, n, AUTOMATIC_ARGS)) if auto else not_built(),
    ]
    show(f"1. ACCESS: JavaScript adds 1 to Python's value {n} times", "microseconds per read+write, lower is faster", access)

    boundaries = [
        one("hand-written glue (JSON pipe)", repeats, lambda: glue_turns(turns)),
        one("omnic shared[...]", repeats, omnic_turns("shared", turns, 0)),
        one("omnic automatic variables", repeats, omnic_turns("automatic", turns, 0, AUTOMATIC_ARGS)) if auto else not_built(),
    ]
    show(f"2. BOUNDARIES: the two languages take turns, {turns} hand-overs",
         "microseconds per hand-over, lower is faster", boundaries)

    big = [
        one("hand-written glue (JSON pipe)", repeats, lambda: glue_turns(big_turns, size)),
        one("omnic shared[...]", repeats, omnic_turns("shared", big_turns, size)),
        one("omnic automatic variables", repeats, omnic_turns("automatic", big_turns, size, AUTOMATIC_ARGS)) if auto else not_built(),
    ]
    show(f"3. BIG VALUE: a list of {size:,} numbers, {big_turns} hand-overs",
         "microseconds per hand-over, lower is faster", big)

    report.update(access=access, boundaries=boundaries, big_value=big, sizes={"n": n, "turns": turns,
                  "big_turns": big_turns, "list_size": size})
    if options.json:
        Path(options.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nsaved {options.json}")
    wrong = [r["method"] for part in (access, boundaries, big) for r in part if r["correct"] is False]
    if wrong:
        print("\nNOT TRUSTED (error or wrong answer):", ", ".join(sorted(set(wrong))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
