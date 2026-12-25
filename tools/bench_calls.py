"""Row 3 check: is a call between Python and JavaScript close to a hand-written pipe?

Run it with `python dev.py bench-calls` (add `--quick` for a short run). It needs
only Python and Node.js and never uses the network.

The target (decided 8 Dec 2026): a call pair costs at most 1.6 times a
hand-written pipe measured in the same run. Timings on one machine vary a lot
from minute to minute, so each round measures Omnic and the pipe one right
after the other, and the check uses the median of the rounds' ratios.

Both directions are measured:

  JavaScript -> Python   `await python.double(i)` in a loop, against Node.js
                         sending one JSON line per call to a Python child
  Python -> JavaScript   `javascript.triple(i)` in a loop, against Python
                         sending one JSON line per call to a Node.js child

Every answer is checked, so a fast but wrong run fails instead of counting.
Exit code 0: both directions meet the target. 1: at least one does not.
`--quick` (3 rounds) only shows that the tool works: near the target, three
rounds are too few to decide, and one quick run gave the opposite verdicts.
It is a separate check, not part of `python dev.py test`.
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
TARGET = 1.6
WARM_UP = 20  # calls before timing starts, in every method

PROGRAM = """
def double(x):
    return x * 2

function triple(x) {{ return x * 3; }}

for (let i = 0; i < {warm}; i++) {{ await python.double(i); }}
let jsTotal = 0;
const started = performance.now();
for (let i = 0; i < {n}; i++) {{ jsTotal += await python.double(i); }}
console.log("js-to-python", (performance.now() - started) * 1000 / {n}, jsTotal);

import time
for warm_call in range({warm}):
    javascript.triple(warm_call)
py_total = 0
began = time.perf_counter()
for call in range({n}):
    py_total += javascript.triple(call)
print("python-to-js", (time.perf_counter() - began) * 1e6 / {n}, py_total)
"""

# The hand-written pipes: one JSON line per call, one per answer.
PYTHON_CHILD = r"""
import json, sys
def double(x):
    return x * 2
for line in sys.stdin:
    message = json.loads(line)
    sys.stdout.write(json.dumps({"id": message["id"], "value": double(message["args"][0])}) + "\n")
    sys.stdout.flush()
"""

NODE_CHILD = r"""
function triple(x) { return x * 3; }
require("readline").createInterface({ input: process.stdin }).on("line", (line) => {
  const message = JSON.parse(line);
  process.stdout.write(JSON.stringify({ id: message.id, value: triple(message.args[0]) }) + "\n");
});
"""

NODE_PARENT = r"""
const [python, n, warm] = [process.argv[1], +process.argv[2], +process.argv[3]];
const child = require("child_process").spawn(python, ["-u", "-c", process.env.BENCH_CHILD],
  { stdio: ["pipe", "pipe", "inherit"] });
let waiting = null;
require("readline").createInterface({ input: child.stdout }).on("line", (line) => {
  const answer = waiting; waiting = null; answer(JSON.parse(line).value);
});
const call = (i) => new Promise((resolve) => {
  waiting = resolve;
  child.stdin.write(JSON.stringify({ id: i, name: "double", args: [i] }) + "\n");
});
(async () => {
  for (let i = 0; i < warm; i++) await call(i);
  let total = 0;
  const started = performance.now();
  for (let i = 0; i < n; i++) total += await call(i);
  console.log((performance.now() - started) * 1000 / n, total);
  child.stdin.end();
})();
"""


def expected(n: int, factor: int) -> int:
    return factor * n * (n - 1) // 2


def omnic_pair(n: int) -> tuple[float, float]:
    """Microseconds per call pair in Omnic: (JavaScript -> Python, Python -> JavaScript)."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "calls.poly"
        path.write_text(PROGRAM.format(n=n, warm=WARM_UP), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, "-m", "omnic", "run", str(path)], capture_output=True, text=True,
            encoding="utf-8", env=dict(os.environ, PYTHONPATH=str(ROOT / "src")), cwd=folder, timeout=300,
        )
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[-300:])
    words = done.stdout.split()
    results = []
    for label, factor in (("js-to-python", 2), ("python-to-js", 3)):
        at = words.index(label)
        if int(float(words[at + 2])) != expected(n, factor):
            raise RuntimeError(f"Omnic {label} gave a wrong total")
        results.append(float(words[at + 1]))
    return results[0], results[1]


def pipe_from_node(n: int) -> float:
    done = subprocess.run(
        [NODE, "-e", NODE_PARENT, sys.executable, str(n), str(WARM_UP)], capture_output=True, text=True,
        env=dict(os.environ, BENCH_CHILD=PYTHON_CHILD), check=True, timeout=300,
    )
    micros, total = done.stdout.split()
    if int(total) != expected(n, 2):
        raise RuntimeError("the Node.js pipe gave a wrong total")
    return float(micros)


def pipe_from_python(n: int) -> float:
    child = subprocess.Popen([NODE, "-e", NODE_CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, bufsize=1)

    def call(i: int) -> int:
        child.stdin.write(json.dumps({"id": i, "name": "triple", "args": [i]}) + "\n")
        child.stdin.flush()
        return json.loads(child.stdout.readline())["value"]

    try:
        for i in range(WARM_UP):
            call(i)
        started = time.perf_counter()
        total = sum(call(i) for i in range(n))
        micros = (time.perf_counter() - started) * 1e6 / n
    finally:
        child.stdin.close()
        child.wait(timeout=30)
    if total != expected(n, 3):
        raise RuntimeError("the Python pipe gave a wrong total")
    return micros


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Row 3: call cost against a hand-written pipe.")
    parser.add_argument("--quick", action="store_true", help="fewer rounds and calls")
    options = parser.parse_args(argv)
    rounds, n = (3, 300) if options.quick else (9, 5000)

    ratios: dict[str, list[float]] = {"JavaScript -> Python": [], "Python -> JavaScript": []}
    print(f"{rounds} rounds of {n} calls; microseconds per call pair")
    for number in range(1, rounds + 1):
        js_to_py, py_to_js = omnic_pair(n)
        node_pipe, python_pipe = pipe_from_node(n), pipe_from_python(n)
        ratios["JavaScript -> Python"].append(js_to_py / node_pipe)
        ratios["Python -> JavaScript"].append(py_to_js / python_pipe)
        print(f"  round {number}: JS->Py {js_to_py:6.1f} vs pipe {node_pipe:6.1f} ({js_to_py / node_pipe:.2f}x)"
              f"   Py->JS {py_to_js:6.1f} vs pipe {python_pipe:6.1f} ({py_to_js / python_pipe:.2f}x)")

    met = True
    for direction, values in ratios.items():
        median = statistics.median(values)
        verdict = "meets" if median <= TARGET else "DOES NOT MEET"
        met = met and median <= TARGET
        print(f"{direction}: median {median:.2f}x the pipe "
              f"(rounds {min(values):.2f}-{max(values):.2f}); {verdict} the target of {TARGET}x")
    return 0 if met else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
