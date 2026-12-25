"""Black-box acceptance test for SPEC.md. Written before either version existed.

Usage: python acceptance.py FOLDER     (FOLDER holds RUN.txt)
Prints one line per check and a final "PASSED x/y".
"""
from pathlib import Path
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

folder = os.path.abspath(sys.argv[1])
command = open(os.path.join(folder, "RUN.txt"), encoding="utf-8").read().strip().splitlines()[0]
env = dict(os.environ, PORT="0", PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"))
process = subprocess.Popen(command, shell=True, cwd=folder, env=env, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           encoding="utf-8", errors="replace")
stderr_lines = []
threading.Thread(target=lambda: stderr_lines.extend(process.stderr), daemon=True).start()

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  -> " + str(detail)[:300]))


def call(method, path, body=None):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    request = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def as_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


base = None
started = time.time()
try:
    while time.time() - started < 60:
        line = process.stdout.readline()
        if not line:
            break
        if "http://127.0.0.1:" in line:
            base = "http://127.0.0.1:" + line.split("http://127.0.0.1:")[1].split("/")[0].strip() + "/"
            break
    threading.Thread(target=lambda: [None for _ in process.stdout], daemon=True).start()
    check("starts with one command and prints its address", base is not None, "".join(stderr_lines)[-500:])
    if base is None:
        raise SystemExit

    status, page = call("GET", "")
    check("GET / serves an HTML page with a form", status == 200 and "<form" in page.lower(), (status, page[:200]))

    ids = []
    for amount, category, date in [(12.5, "food", "2026-11-03"), (7.25, "food", "2026-11-10"),
                                   (40, "travel", "2026-11-20"), (99, "travel", "2026-10-31")]:
        status, text = call("POST", "api/expenses", {"amount": amount, "category": category, "date": date})
        body = as_json(text) or {}
        ids.append(body.get("id"))
        check(f"add {category} {amount} {date} -> 201 with id", status == 201 and isinstance(body.get("id"), int), (status, text))
    check("ids are distinct", len(set(ids)) == 4, ids)

    status, text = call("GET", "api/summary?month=2026-11")
    summary = as_json(text) or {}
    expected = {"month": "2026-11", "count": 3, "total": 59.75, "median": 12.5,
                "by_category": {"food": 19.75, "travel": 40}}
    check("November summary is exact", status == 200 and summary == expected, (status, text))

    status, text = call("GET", "api/summary?month=2026-12")
    check("empty month", status == 200 and as_json(text) == {"month": "2026-12", "count": 0, "total": 0,
                                                              "median": 0, "by_category": {}}, (status, text))

    for name, body in [("amount missing", {"category": "x", "date": "2026-11-01"}),
                       ("amount not a number", {"amount": "12", "category": "x", "date": "2026-11-01"}),
                       ("amount zero", {"amount": 0, "category": "x", "date": "2026-11-01"}),
                       ("category blank", {"amount": 5, "category": "   ", "date": "2026-11-01"}),
                       ("impossible date", {"amount": 5, "category": "x", "date": "2026-02-30"}),
                       ("wrong date form", {"amount": 5, "category": "x", "date": "1/11/2026"}),
                       ("body not JSON", b"{oops")]:
        status, text = call("POST", "api/expenses", body)
        check(f"rejects {name} with 400 and an error", status == 400 and isinstance((as_json(text) or {}).get("error"), str), (status, text))
    for month in ["", "?month=2026-13", "?month=nov"]:
        status, text = call("GET", "api/summary" + month)
        check(f"rejects summary {month or '(no month)'} with 400", status == 400 and isinstance((as_json(text) or {}).get("error"), str), (status, text))

    with ThreadPoolExecutor(max_workers=10) as pool:
        answers = list(pool.map(lambda n: call("POST", "api/expenses", {"amount": 1, "category": "load", "date": "2026-09-15"}), range(50)))
    check("50 concurrent adds all succeed", [status for status, _ in answers] == [201] * 50, [s for s, _ in answers][:10])
    status, text = call("GET", "api/summary?month=2026-09")
    summary = as_json(text) or {}
    check("none lost under load", summary.get("count") == 50 and summary.get("total") == 50, (status, text))
finally:
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    print(f"PASSED {sum(results)}/{len(results)}")
