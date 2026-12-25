"""Black-box checks for CHANGE.md. Written before either version was changed.

Usage: python acceptance_change.py FOLDER     (FOLDER holds RUN.txt; start from an empty database)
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

folder = os.path.abspath(sys.argv[1])
command = open(os.path.join(folder, "RUN.txt"), encoding="utf-8").read().strip().splitlines()[0]
env = dict(os.environ, PORT="0", PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"))
process = subprocess.Popen(command, shell=True, cwd=folder, env=env, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           encoding="utf-8", errors="replace")
threading.Thread(target=lambda: [None for _ in process.stderr], daemon=True).start()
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


def error_body(status, text, code):
    return status == code and isinstance((as_json(text) or {}).get("error"), str)


base = None
try:
    started = time.time()
    while time.time() - started < 60:
        line = process.stdout.readline()
        if not line:
            break
        if "http://127.0.0.1:" in line:
            base = "http://127.0.0.1:" + line.split("http://127.0.0.1:")[1].split("/")[0].strip() + "/"
            break
    threading.Thread(target=lambda: [None for _ in process.stdout], daemon=True).start()
    check("starts", base is not None)
    if base is None:
        raise SystemExit

    def add(amount, category, date, note=None):
        body = {"amount": amount, "category": category, "date": date}
        if note is not None:
            body["note"] = note
        status, text = call("POST", "api/expenses", body)
        return status, (as_json(text) or {}).get("id"), text

    s1, lunch, t = add(10, "food", "2025-03-05", "  lunch  ")
    check("add with a note", s1 == 201 and isinstance(lunch, int), t)
    s2, taxi, t = add(30, "travel", "2025-03-02")
    check("add without a note still works", s2 == 201 and isinstance(taxi, int), t)
    s3, snack, t = add(4.5, "food", "2025-03-05", "snack")
    check("add another", s3 == 201 and isinstance(snack, int), t)
    status, _, t = add(1, "food", "2025-03-06", "x" * 201)
    check("note over 200 characters -> 400", error_body(status, t, 400), (status, t))
    status, _, t = add(1, "food", "2025-03-06", 42)
    check("note that is not text -> 400", error_body(status, t, 400), (status, t))
    status, _, t = add(1, "food", "2025-03-06", "y" * 200)
    check("note of exactly 200 characters is fine", status == 201, (status, t))

    status, text = call("GET", "api/expenses?month=2025-03")
    listing = as_json(text)
    expected = [
        {"id": taxi, "amount": 30, "category": "travel", "date": "2025-03-02", "note": ""},
        {"id": lunch, "amount": 10, "category": "food", "date": "2025-03-05", "note": "lunch"},
        {"id": snack, "amount": 4.5, "category": "food", "date": "2025-03-05", "note": "snack"},
    ]
    check("list is exact, sorted by date then id, notes trimmed",
          status == 200 and isinstance(listing, list) and listing[:3] == expected and len(listing) == 4,
          (status, text[:300]))
    for month in ["", "?month=2025-3", "?month=march"]:
        status, text = call("GET", "api/expenses" + month)
        check(f"list rejects {month or '(no month)'} with 400", error_body(status, text, 400), (status, text))

    status, text = call("GET", "api/summary?month=2025-03&category=food")
    check("summary filtered by category",
          status == 200 and as_json(text) == {"month": "2025-03", "count": 3, "total": 15.5, "median": 4.5,
                                              "by_category": {"food": 15.5}}, (status, text))
    status, text = call("GET", "api/summary?month=2025-03&category=books")
    check("filter with no matches", status == 200 and as_json(text) == {"month": "2025-03", "count": 0, "total": 0,
                                                                          "median": 0, "by_category": {}}, (status, text))
    status, text = call("GET", "api/summary?month=2025-03")
    check("summary without filter unchanged",
          status == 200 and as_json(text) == {"month": "2025-03", "count": 4, "total": 45.5, "median": 7.25,
                                              "by_category": {"food": 15.5, "travel": 30}}, (status, text))

    status, text = call("DELETE", f"api/expenses/{lunch}")
    check("delete -> 204 with no body", status == 204 and text == "", (status, text))
    status, text = call("DELETE", f"api/expenses/{lunch}")
    check("delete again -> 404 with error", error_body(status, text, 404), (status, text))
    status, text = call("DELETE", "api/expenses/abc")
    check("delete a non-number id -> 404 with error", error_body(status, text, 404), (status, text))
    status, text = call("GET", "api/expenses?month=2025-03")
    check("deleted expense gone from the list",
          status == 200 and [item.get("id") for item in (as_json(text) or [])][:2] == [taxi, snack], (status, text[:200]))
    status, text = call("GET", "api/summary?month=2025-03")
    check("deleted expense gone from the summary",
          status == 200 and (as_json(text) or {}).get("count") == 3 and (as_json(text) or {}).get("total") == 35.5,
          (status, text))

    status, page = call("GET", "")
    check("page mentions notes and delete", status == 200 and "delete" in page.lower() and "note" in page.lower(),
          (status, page[:200]))

    status, text = call("POST", "api/expenses", {"amount": 0, "category": "x", "date": "2025-03-01"})
    check("old rule still holds (amount 0 -> 400)", error_body(status, text, 400), (status, text))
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
