"""Self-test pair, Python side (see expected.json). Each function has a twin in pair.mjs and pair.ts."""

import datetime


# Known differences: each must be found.
def nan_vs_null(x):
    return {"ratio": x / 0.0 if x else float("nan")}


def negative_zero(x):
    return round(x)


def big_int(n):
    return n * 3


def undefined_key(name):
    return {"name": name}


def floor_div(a, b):
    return a // b


def round_half(x):
    return round(x)


def strip_text(s):
    return s.strip()


def missing_key(key):
    return {"a": 1}[key]


def sorted_copy(xs):
    return sorted(xs)


def pair_of(a, b):
    return (a, b)


def key_order(x):
    return {"b": x, "2": x}


def later(x):
    return x + 1


# Matching controls: each must pass.
def count(xs):
    return len(xs)


def whole_float(x):
    return float(x)


def same_object(x):
    return {"value": x, "label": "x"}


def nothing(x):
    return None


def same_error(x):
    return None + x


def nan_both(x):
    return float("nan")


def set_of(xs):
    return set(xs)


async def async_both(x):
    return x * 2


def new_year(x):
    return datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)


def noisy(x):
    print("output from the user's code")
    return x


# Must be reported as incomplete, never as "no difference".
def gives_function(x):
    return lambda: x


def identity(n):
    return n
