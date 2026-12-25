"""The JSON-lines protocol between the coordinator and process workers.

The coordinator writes one JSON object per line to the worker's standard
input:

    {"op": "run", "id": 1, "code": "...", "file": "demo.poly", "line": 4, "store": {...}}
    {"op": "finish"}                (no more blocks; say "drained" when idle)
    {"op": "call", "call": 7, "name": "total", "args": [1, 2]}      (run a function)
    {"op": "returned", "call": 3, "ok": true, "value": 42}          (answer to its call)
    {"op": "link", "peer": "python", "address": "...", "secret": "..."}   (see below)
    {"op": "exit"}

The worker writes one JSON object per line to its standard output. Each
protocol line starts with a random token that only the coordinator and the
worker know, so ordinary output that slips through (for example from a
subprocess) is never mistaken for a reply:

    <token>{"event": "ready", "protocol": 1, "runtime": "Python 3.14.3"}
    <token>{"event": "output", "id": 1, "stream": "stdout", "text": "hello\\n"}
    <token>{"event": "result", "id": 1, "ok": true, "store": {...}}
    <token>{"event": "result", "id": 1, "ok": false,
            "error": {"kind": "runtime", "message": "...", "line": 12}}
    <token>{"event": "fault", "error": {...}}        (failure outside a block)
    <token>{"event": "drained"}                      (after "finish": nothing left to do)
    <token>{"event": "call", "call": 3, "target": "python", "name": "total", "args": [1, 2]}
    <token>{"event": "returned", "call": 7, "ok": true, "value": 42}

Calls let code in one language run a function in another. The coordinator
passes each call to the target worker and its answer back, checking the
values on the way. With crossing variables, calls and answers carry names
(changed values), versions, replaced (last replacement versions) and same
(aliases). Outside a block the caller reports changes in a "names" event,
with the same variable fields as a successful block result.

A use of a live object is a call with `handle` (the object's handle, whose
owner is the target) and `use` ("get", "set", "call" or "value"); `name` is the
member, or "" for the object itself. An answer to "get" may say
"callable": true instead of giving a value: the member is a method.

On Windows, two runtimes also get a direct channel for calls. The one that
listens is given its pipe name and a secret in the environment and says
"link": true in its "ready" event; the coordinator then sends the other a
"link" request. The caller's first line is "<secret> <its language>"; the
listener answers {"op": "welcome"}. From then on these lines, without a token,
travel between the two:

    {"op": "call", "call": 3, "name": "total", "args": [1, 2], "seen": 4}
    {"op": "returned", "call": 3, "ok": true, "value": 42, "seen": 9}

Values on the channel are checked only by the worker that sends them. `seen`
is the number of output events the sender has produced; the receiver adds
"after": {"python": 9} to its next event, and the coordinator passes that
event on only after as many of Python's output events (see ordering.py).

A call a block did not wait for could still be on the channel when the next
block starts elsewhere. So a JavaScript "result" says how many calls it has
sent directly so far, "sent": {"python": 3}, and Python's next "run" request
carries "wait": {"javascript": 3}: Python starts the block only once it has
started that many calls, or the channel is gone.

This module checks every reply before the coordinator uses it.
"""

from __future__ import annotations

import json
from typing import Any

from omnic.adapters.base import BlockError, BlockResult, TraceFrame
from omnic.errors import ProtocolError, SharedValueError
from omnic.shared import is_handle, validate_store, validate_value

PROTOCOL_VERSION = 1
_ERROR_KINDS = {"runtime", "shared", "exit"}


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


def decode_line(text: str) -> dict[str, Any]:
    """Parse one protocol line (without its token) into a checked event."""
    try:
        event = json.loads(
            text, object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError) as error:
        raise ProtocolError(f"reply is not valid JSON ({error})") from None
    if not isinstance(event, dict):
        raise ProtocolError("reply is not a JSON object")
    after = event.get("after", {})
    if not isinstance(after, dict) or not all(type(count) is int and count >= 0 for count in after.values()):
        raise ProtocolError("`after` must map languages to counts of output messages")
    sent = event.get("sent", {})
    if not isinstance(sent, dict) or not all(type(count) is int and count >= 0 for count in sent.values()):
        raise ProtocolError("`sent` must map languages to counts of calls")
    kind = event.get("event")
    if kind == "ready":
        if event.get("protocol") != PROTOCOL_VERSION:
            raise ProtocolError(
                f"worker speaks protocol {event.get('protocol')!r}, "
                f"expected {PROTOCOL_VERSION}"
            )
    elif kind == "output":
        if event.get("stream") not in ("stdout", "stderr"):
            raise ProtocolError("output event has an unknown stream")
        if not isinstance(event.get("text"), str):
            raise ProtocolError("output event has no text")
    elif kind == "result":
        if type(event.get("id")) is not int:
            raise ProtocolError("result event has no numeric id")
        if type(event.get("ok")) is not bool:
            raise ProtocolError("result event has no true/false `ok` field")
        if event["ok"]:
            if not isinstance(event.get("store"), dict):
                raise ProtocolError("successful result has no `store` object")
            _check_fields(event)
        else:
            parse_error(event.get("error"))
    elif kind == "names":
        _check_fields(event)
    elif kind == "fault":
        parse_error(event.get("error"))
    elif kind == "drained":
        pass  # the runtime has nothing left to do
    elif kind == "call":
        if type(event.get("call")) is not int:
            raise ProtocolError("call event has no numeric id")
        if not isinstance(event.get("target"), str) or not isinstance(event.get("name"), str):
            raise ProtocolError("call event needs a target language and a function name")
        if not isinstance(event.get("args"), list):
            raise ProtocolError("call event has no argument list")
        if "handle" in event or "use" in event:
            handle = event.get("handle")
            if not is_handle(handle) or handle["owner"] != event["target"]:
                raise ProtocolError("call event has a `handle` that is not a live handle of its target")
            if event.get("use") not in ("get", "set", "call", "value"):
                raise ProtocolError("call event has an unknown `use`")
            if event["use"] in ("get", "set") and not event["name"]:
                raise ProtocolError("call event reads or sets a member without a name")
            if event["use"] == "set" and len(event["args"]) != 1:
                raise ProtocolError("call event sets a member to more or fewer than one value")
    elif kind == "returned":
        if type(event.get("call")) is not int:
            raise ProtocolError("returned event has no numeric id")
        if type(event.get("ok")) is not bool:
            raise ProtocolError("returned event has no true/false `ok` field")
        if type(event.get("callable", False)) is not bool:
            raise ProtocolError("returned event `callable` must be true or false")
        if event["ok"]:
            if "value" not in event:
                raise ProtocolError("successful return has no value")
        elif not isinstance(event.get("error"), dict) or not isinstance(event["error"].get("message"), str):
            raise ProtocolError("failed return has no error message")
    else:
        raise ProtocolError(f"reply has an unknown event type {kind!r}")
    if kind in ("call", "returned") and any(
        key in event for key in ("names", "versions", "replaced", "same", "in_place")
    ):
        _check_fields(event)
    return event


def parse_error(raw: Any) -> BlockError:
    """Check the `error` object of a result or fault event."""
    if not isinstance(raw, dict):
        raise ProtocolError("failed result has no `error` object")
    message = raw.get("message")
    if not isinstance(message, str) or not message:
        raise ProtocolError("error has no message")
    kind = raw.get("kind", "runtime")
    if kind not in _ERROR_KINDS:
        raise ProtocolError(f"error has an unknown kind {kind!r}")
    line = raw.get("line")
    if line is not None and (type(line) is not int or line < 1):
        raise ProtocolError("error line must be a positive whole number")
    column = raw.get("column")
    if column is not None and (type(column) is not int or column < 1):
        raise ProtocolError("error column must be a positive whole number")
    frames = []
    trace = raw.get("trace", [])
    if not isinstance(trace, list):
        raise ProtocolError("error trace must be a list")
    for frame in trace:
        if (
            not isinstance(frame, dict)
            or type(frame.get("line")) is not int
            or frame["line"] < 1
            or not isinstance(frame.get("function", ""), str)
        ):
            raise ProtocolError("error trace has an invalid frame")
        frames.append(TraceFrame(line=frame["line"], function=frame.get("function", "")))
    return BlockError(kind=kind, message=message, line=line, column=column, trace=tuple(frames))


def _is_name_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def checked_names(event: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, str]]] | BlockError:
    """Validate the plain variables a successful result reports (see names.py)."""
    names: dict[str, Any] = {}
    try:
        for name, value in event.get("names", {}).items():
            names[name] = validate_value(value, f"`{name}`")
    except SharedValueError as error:
        return BlockError(kind="shared", message=str(error))
    return names, dict(event.get("unshared", {}))


def checked_store(event: dict[str, Any]) -> dict[str, Any] | BlockError:
    """Validate the shared data of a successful result."""
    try:
        return validate_store(event["store"])
    except SharedValueError as error:
        return BlockError(kind="shared", message=str(error))


def _check_fields(event: dict[str, Any]) -> None:
    names = event.get("names", {})
    if not isinstance(names, dict):
        raise ProtocolError("`names` must be an object")
    unshared = event.get("unshared", {})
    if not isinstance(unshared, dict) or not all(
        isinstance(item, dict) and isinstance(item.get("type"), str)
        and isinstance(item.get("message"), str) for item in unshared.values()
    ):
        raise ProtocolError("`unshared` must map names to {type, message}")
    for key in ("in_place", "both"):
        if not _is_name_list(event.get(key, [])):
            raise ProtocolError(f"`{key}` must be a list of names")
    same = event.get("same", [])
    if not isinstance(same, list) or not all(map(_is_name_list, same)):
        raise ProtocolError("`same` must be a list of lists of names")
    for key in ("versions", "replaced"):
        counts = event.get(key, {})
        if not isinstance(counts, dict) or not all(
            type(v) is int and 0 < v <= 2**53 - 1 for v in counts.values()
        ):
            raise ProtocolError(f"`{key}` must map names to positive version numbers")
    versions = event.get("versions", {})
    if "versions" in event or event["event"] != "result":
        if not (names.keys() | unshared.keys() | set(event.get("both", ()))) <= versions.keys():
            raise ProtocolError("missing variable version")
        if not names.keys() <= event.get("replaced", {}).keys():
            raise ProtocolError("missing replacement version")
    if any(v > versions.get(k, 0) for k, v in event.get("replaced", {}).items()):
        raise ProtocolError("invalid replacement version")


def checked_changes(event: dict[str, Any], store: dict[str, Any] | None = None) -> BlockResult:
    """Check values from a block or a background call before recording them."""
    reported = checked_names(event)
    if isinstance(reported, BlockError):
        return BlockResult(error=reported)
    return BlockResult(
        store=store, names=reported[0], unshared=reported[1],
        in_place=tuple(event.get("in_place", ())),
        same=tuple(tuple(group) for group in event.get("same", ())),
        versions=event.get("versions", {}), replaced=event.get("replaced", {}),
        both=tuple(event.get("both", ())),
    )


def call_changes(event: dict[str, Any]) -> dict[str, Any]:
    """Copy only the variable fields of a relayed call or answer."""
    if "versions" not in event:
        return {}
    fields = {key: event[key] for key in ("versions", "replaced", "same") if key in event}
    fields["names"] = {name: validate_value(value, f"`{name}`")
                       for name, value in event.get("names", {}).items()}
    return fields
