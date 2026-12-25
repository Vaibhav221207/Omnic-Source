"""Rules for values that may cross between runtimes through `shared`.

Shared data travels as JSON text, so only JSON-like values are allowed:

* text, booleans, and the empty value (Python `None`, JavaScript `null`);
* finite numbers; whole numbers must fit JavaScript's safe integer range;
* lists, and dictionaries whose keys are text, nested from the same types.

Every worker checks its own values first so it can give a message in its
language's words. The coordinator checks again here before publishing a result
to the next block, because it must not trust a reply blindly.
"""

from __future__ import annotations

import json
import math
from typing import Any

from omnic.errors import SharedValueError

MAX_SAFE_INTEGER = 2**53 - 1
MAX_DEPTH = 64
MAX_STORE_BYTES = 16 * 1024 * 1024


def describe_path(path: tuple[Any, ...]) -> str:
    """Turn ("items", 2, "name") into shared["items"][2]["name"]."""
    text = "shared"
    for part in path:
        text += f"[{json.dumps(part)}]" if isinstance(part, str) else f"[{part}]"
    return text


def _has_lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(char) <= 0xDFFF for char in text)


HANDLE_KEY = "$omnic_handle"


def is_handle(value: Any) -> bool:
    """A live handle: an object that stays in its own runtime (`owner`).

    It travels as {"$omnic_handle": <number>, "owner": <language>} and nothing else.
    """
    return (
        isinstance(value, dict) and set(value) == {HANDLE_KEY, "owner"}
        and type(value[HANDLE_KEY]) is int and value[HANDLE_KEY] >= 0
        and isinstance(value["owner"], str) and value["owner"] != ""
    )


def _check(value: Any, path: tuple[Any, ...], open_containers: set[int]) -> Any:
    where = describe_path(path)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        if _has_lone_surrogate(value):
            raise SharedValueError(f"{where} contains text that is not valid Unicode.")
        return value
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise SharedValueError(
                f"{where} is {value}, which is outside the whole-number range "
                f"that JavaScript can represent exactly (±{MAX_SAFE_INTEGER})."
            )
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SharedValueError(f"{where} is {value}; only finite numbers can be shared.")
        if value.is_integer() and abs(value) > MAX_SAFE_INTEGER:
            raise SharedValueError(
                f"{where} is {value}, which is outside the whole-number range "
                f"that JavaScript can represent exactly (±{MAX_SAFE_INTEGER})."
            )
        return value
    if isinstance(value, (list, tuple, dict)):
        if len(path) >= MAX_DEPTH:
            raise SharedValueError(f"{where} is nested more than {MAX_DEPTH} levels deep.")
        if id(value) in open_containers:
            raise SharedValueError(f"{where} contains itself; circular data cannot be shared.")
        open_containers.add(id(value))
        try:
            if isinstance(value, dict) and HANDLE_KEY in value:
                if not is_handle(value):
                    raise SharedValueError(
                        f"{where} is not a valid live handle: a value with the key "
                        f"{HANDLE_KEY!r} must have exactly a whole number there and an `owner`."
                    )
                return dict(value)
            if isinstance(value, dict):
                result: Any = {}
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise SharedValueError(
                            f"{where} has the key {key!r} ({type(key).__name__}); "
                            "shared dictionary keys must be text."
                        )
                    if _has_lone_surrogate(key):
                        raise SharedValueError(f"{where} has a key that is not valid Unicode.")
                    result[key] = _check(item, path + (key,), open_containers)
                return result
            return [
                _check(item, path + (index,), open_containers)
                for index, item in enumerate(value)
            ]
        finally:
            open_containers.discard(id(value))
    raise SharedValueError(
        f"{where} is a {type(value).__name__}, which cannot be shared. "
        "Use text, numbers, booleans, None, lists, or dictionaries with text keys."
    )


def validate_store(store: Any) -> dict[str, Any]:
    """Return a clean copy of `store`, or raise SharedValueError naming the entry.

    Tuples are accepted and become lists, because JSON has no tuple.
    """
    if not isinstance(store, dict):
        raise SharedValueError(
            f"`shared` must stay a dictionary, but it is now a {type(store).__name__}."
        )
    return _check(store, (), set())


def validate_value(value: Any, what: str) -> Any:
    """Check one value passed between languages (a call's argument or result).

    `what` names it in the message, for example "argument 1 of python.total".
    """
    try:
        return _check(value, (), set())
    except SharedValueError as error:
        raise SharedValueError(str(error).replace("shared", what, 1)) from None


def encode_store(store: dict[str, Any]) -> str:
    """Serialise a validated store, enforcing the total size limit."""
    text = json.dumps(store, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    if len(text) > MAX_STORE_BYTES:
        raise SharedValueError(
            f"`shared` is {len(text)} bytes as JSON; the limit is {MAX_STORE_BYTES} bytes."
        )
    return text
