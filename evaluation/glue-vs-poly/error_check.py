"""Plant the same bug in a copy of each version and show what a developer sees.

The bug: the median line uses a name that does not exist (`undefined_rate`).
Prints the HTTP answer to the summary request and everything the program printed.
"""
from pathlib import Path
import json, os, shutil, subprocess, sys, threading, time, urllib.error, urllib.request

root = os.path.dirname(os.path.abspath(__file__))
for name, source in [("standard", "expenses.py"), ("poly", "app.poly")]:
    copy = os.path.join(root, "bug-" + name)
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(os.path.join(root, name), copy,
                    ignore=shutil.ignore_patterns(".tmp", "*.sqlite3", "*.db", "BRIEF.md", "SPEC.md"))
    path = os.path.join(copy, source)
    text = open(path, encoding="utf-8").read()
    planted = text.replace("statistics.median(amounts)", "statistics.median(amounts) + undefined_rate", 1)
    assert planted != text
    open(path, "w", encoding="utf-8").write(planted)
    line_no = next(i for i, l in enumerate(planted.splitlines(), 1) if "undefined_rate" in l)

    command = open(os.path.join(copy, "RUN.txt"), encoding="utf-8").read().strip()
    env = dict(os.environ, PORT="0", PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"))
    process = subprocess.Popen(command, shell=True, cwd=copy, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               encoding="utf-8", errors="replace")
    out, err = [], []
    base = None
    while True:
        line = process.stdout.readline()
        if not line:
            break
        out.append(line)
        if "http://127.0.0.1:" in line:
            base = "http://127.0.0.1:" + line.split("http://127.0.0.1:")[1].split("/")[0].strip() + "/"
            break
    threading.Thread(target=lambda: out.extend(process.stdout), daemon=True).start()
    threading.Thread(target=lambda: err.extend(process.stderr), daemon=True).start()
    request = urllib.request.Request(base + "api/expenses", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"amount": 5, "category": "x", "date": "2026-11-01"}).encode())
    urllib.request.urlopen(request, timeout=20).read()
    try:
        with urllib.request.urlopen(base + "api/summary?month=2026-11", timeout=20) as response:
            answer = (response.status, response.read().decode())
    except urllib.error.HTTPError as error:
        answer = (error.code, error.read().decode())
    except Exception as error:
        answer = ("no answer", repr(error))
    time.sleep(1)
    alive = process.poll() is None
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    time.sleep(0.5)
    print(f"===== {name}: bug planted in {source} line {line_no}")
    print("HTTP answer:", answer)
    print("program still running after the error:", alive)
    print("program output (stdout):", "".join(out[1:])[-1500:] or "(nothing)")
    print("program output (stderr):", "".join(err)[-1500:] or "(nothing)")
