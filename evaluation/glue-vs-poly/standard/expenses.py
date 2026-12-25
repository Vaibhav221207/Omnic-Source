import datetime
import json
import math
import re
import sqlite3
import statistics
import sys
import traceback
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, getcontext


def add(db, data):
    if not isinstance(data, dict):
        raise ValueError("Expected an expense object")
    amount = data.get("amount")
    if type(amount) not in (int, float) or not math.isfinite(amount) or amount <= 0:
        raise ValueError("Amount must be a positive number")
    category = data.get("category")
    if not isinstance(category, str) or not category.strip():
        raise ValueError("Enter a category")
    date = data.get("date")
    if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise ValueError("Use YYYY-MM-DD")
    datetime.date.fromisoformat(date)
    with db:
        row = db.execute("INSERT INTO expenses(amount, category, date) VALUES (?, ?, ?)",
                         (str(amount), category.strip(), date))
    return 201, {"id": row.lastrowid}


def money(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def summary(db, month):
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise ValueError("Use YYYY-MM")
    datetime.date.fromisoformat(month + "-01")
    amounts = []
    totals = defaultdict(Decimal)
    for category, raw in db.execute(
            "SELECT category, amount FROM expenses WHERE date BETWEEN ? AND ?",
            (month + "-01", month + "-31")):
        amount = Decimal(raw)
        amounts.append(amount)
        totals[category] += amount
    return 200, {
        "month": month, "count": len(amounts),
        "total": money(sum(amounts, Decimal(0))),
        "median": money(statistics.median(amounts)) if amounts else 0,
        "by_category": {key: money(value) for key, value in totals.items()},
    }


def main():
    # Keep decimal digits until the summary, including half-cent medians.
    getcontext().prec = 650
    db = sqlite3.connect("expenses.sqlite3")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY, amount TEXT NOT NULL,
            category TEXT NOT NULL, date TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS expense_date ON expenses(date)")
        print("ready")
        for line in sys.stdin.buffer:
            try:
                op, value = json.loads(line)
                result = add(db, value) if op == "add" else summary(db, value)
                reply = json.dumps(result, allow_nan=False)
            except ValueError as exc:
                reply = json.dumps([400, {"error": str(exc)}])
            except Exception:
                traceback.print_exc()
                reply = json.dumps([500, {"error": "Could not process expense"}])
            print(reply)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
