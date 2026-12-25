"""Python worker: runs the Python blocks of one Omnic program.

This file runs inside the Python that executes the user's blocks. It must not
import the `omnic` package, because that Python may be a different
installation from the one that runs Omnic itself.

It reads one JSON request per line from standard input and writes replies to
standard output, each prefixed with a secret token (see omnic/protocol.py).
The user's variables live in one dictionary that survives between blocks.
"""

import collections
import hmac
import io
import itertools
import json
import math
import numbers
import os
import queue
import sys
import threading
import time
import traceback

PROTOCOL_VERSION = 1
MAX_SAFE_INTEGER = 2**53 - 1
MAX_DEPTH = 64

_token = os.environ.pop("OMNIC_WORKER_TOKEN", "")
_link_address = os.environ.pop("OMNIC_LINK_ADDRESS", "")
_link_secret = os.environ.pop("OMNIC_LINK_SECRET", "")
_protocol_out = sys.stdout.buffer
_protocol_in = sys.stdin.buffer
if os.environ.get("OMNIC_INPUT_HANDLE"):
    # Requests come on a pipe of their own (see ProcessWorker's private_input).
    import msvcrt

    _protocol_in = os.fdopen(msvcrt.open_osfhandle(int(os.environ.pop("OMNIC_INPUT_HANDLE")), os.O_RDONLY), "rb")


# Threads started by a block (a web server, for example) may print at any
# time, so everything that writes to the protocol pipe takes this lock.
_lock = threading.RLock()


# With a direct channel to another runtime, Omnic keeps the two runtimes' output
# in order using these (see omnic/ordering.py).
_outputs_sent = 0  # output events sent to Omnic
_noted = {}  # language -> the highest output count it has told us
_follows = {}  # what to put on our next event: language -> output count
_follows_lock = threading.Lock()  # not _lock: the link's reader never waits for a writer


def note_seen(language, count):
    with _follows_lock:
        if count > _noted.get(language, 0):
            _noted[language] = _follows[language] = count


def send(message):
    with _lock:
        if _follows:
            with _follows_lock:
                message = dict(message, after=dict(_follows))
                _follows.clear()
        line = _token + json.dumps(message, ensure_ascii=True, allow_nan=False) + "\n"
        _protocol_out.write(line.encode("ascii"))
        _protocol_out.flush()


# ----- capturing print() and other output -------------------------------------

_current_id = 0
_pending_stream = None
_pending_parts = []


def flush_output():
    global _pending_stream, _pending_parts, _outputs_sent
    with _lock:
        if _pending_parts:
            _outputs_sent += 1
            text = "".join(_pending_parts)
            stream = _pending_stream
            _pending_stream, _pending_parts = None, []
            send({"event": "output", "id": _current_id, "stream": stream, "text": text})


def add_output(stream, text):
    global _pending_stream
    if not text:
        return
    with _lock:
        if _pending_stream != stream:
            flush_output()
            _pending_stream = stream
        _pending_parts.append(text)
        # Send whole lines promptly so long-running blocks show progress.
        if "\n" in text or sum(map(len, _pending_parts)) > 8192:
            flush_output()


class _BytesToText(io.RawIOBase):
    """Lets code that writes bytes to sys.stdout.buffer still be captured."""

    def __init__(self, stream):
        self._stream = stream

    def writable(self):
        return True

    def write(self, data):
        add_output(self._stream, bytes(data).decode("utf-8", "replace"))
        return len(data)


class CapturedStream(io.TextIOBase):
    def __init__(self, stream):
        self._stream = stream
        self.buffer = _BytesToText(stream)

    encoding = "utf-8"
    errors = "replace"

    def writable(self):
        return True

    def isatty(self):
        return False

    def write(self, text):
        if not isinstance(text, str):
            raise TypeError("write() argument must be str, not " + type(text).__name__)
        add_output(self._stream, text)
        return len(text)

    def flush(self):
        flush_output()


class NoInput(io.TextIOBase):
    """Standard input carries Omnic's own messages, so blocks cannot read it."""

    def readable(self):
        return True

    def read(self, *args):
        raise RuntimeError("Interactive input is not available inside Omnic blocks.")

    readline = read


# ----- shared data ----------------------------------------------------------------


class SharedError(Exception):
    pass


HANDLE_KEY = "$omnic_handle"
_HANDLE_BYTES = HANDLE_KEY.encode("ascii")


# ----- live handles: objects that stay in their own language -----------------------
# live(x) shares x as a handle instead of a copy. A handle travels as
# {"$omnic_handle": <number>, "owner": "python"}; the owner keeps the object in
# `_owned`, and another language uses it through a stand-in that sends each use
# back here. Once an object has been made live it is always shared as a handle.


class Live:
    """What live(x) gives back: x, marked to be shared as a handle."""

    __slots__ = ("target",)

    def __init__(self, target):
        self.target = target

    def __repr__(self):
        return "live(%r)" % (self.target,)


_owned = {}  # handle number -> an object of this program
_numbers = {}  # id(object) -> its handle number (the object is kept alive by _owned)
_proxies = {}  # (owner, number) -> Handle, so one object has one stand-in here
_handle_numbers = itertools.count(1)
_handles_lock = threading.Lock()


def is_handle(value):
    return (
        type(value) is dict and len(value) == 2 and type(value.get(HANDLE_KEY)) is int
        and value[HANDLE_KEY] >= 0 and isinstance(value.get("owner"), str) and value["owner"] != ""
    )


def own(target):
    """The handle for one of this program's objects."""
    with _handles_lock:
        number = _numbers.get(id(target))
        if number is None or _owned.get(number) is not target:
            number = next(_handle_numbers)
            _owned[number] = target
            _numbers[id(target)] = number
    return {HANDLE_KEY: number, "owner": "python"}


def live_ref(value):
    """The handle `value` travels as, or None if it travels as a copy."""
    if type(value) is Live:
        return live_ref(value.target) or own(value.target)
    if type(value) is Handle:
        return dict(object.__getattribute__(value, "_omnic_ref"))
    number = _numbers.get(id(value))
    if number is not None and _owned.get(number) is value:
        return {HANDLE_KEY: number, "owner": "python"}
    return None


def revive(value):
    """Turn the handles in freshly decoded data into objects (ours) or stand-ins."""
    if type(value) is dict:
        if HANDLE_KEY in value and is_handle(value):
            if value["owner"] == "python":
                target = _owned.get(value[HANDLE_KEY])
                if target is None:
                    raise SharedError("a live handle points to a Python object that does not exist.")
                return target
            key = (value["owner"], value[HANDLE_KEY])
            with _handles_lock:
                handle = _proxies.get(key)
                if handle is None:
                    handle = _proxies[key] = Handle(value)
            return handle
        for key, item in value.items():
            if type(item) in (dict, list):
                value[key] = revive(item)
    elif type(value) is list:
        for index, item in enumerate(value):
            if type(item) in (dict, list):
                value[index] = revive(item)
    return value


class Handle:
    """An object of another language, used from Python.

    Reading `handle.name`, setting it, and calling the handle or one of its
    methods each go to the language that owns the object, and wait for it.
    """

    __slots__ = ("_omnic_ref",)

    def __init__(self, ref):
        object.__setattr__(self, "_omnic_ref", ref)

    def __repr__(self):
        ref = object.__getattribute__(self, "_omnic_ref")
        return "<live %s object %d>" % (ref["owner"], ref[HANDLE_KEY])

    def _omnic_use(self, use, name="", arguments=()):
        ref = object.__getattribute__(self, "_omnic_ref")
        what = use_name(ref, name)
        cleaned = [
            clean_shared(value, root="argument %d of %s" % (position, what))
            for position, value in enumerate(arguments, start=1)
        ]
        reply = call_out(ref["owner"], {"name": name, "args": cleaned, "handle": dict(ref), "use": use}, what)
        if reply.get("callable"):
            return _Member(self, name)
        return reply["value"]

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self._omnic_use("get", name)

    def __setattr__(self, name, value):
        self._omnic_use("set", name, (value,))

    def __call__(self, *arguments):
        return self._omnic_use("call", "", arguments)


class _Member:
    """A method of a live object of another language."""

    __slots__ = ("_handle", "_name")

    def __init__(self, handle, name):
        self._handle, self._name = handle, name

    def __call__(self, *arguments):
        return self._handle._omnic_use("call", self._name, arguments)

    def __repr__(self):
        return "<method %s of %r>" % (self._name, self._handle)


class _LiveFunction:
    """live(x): share x as a handle. live.value(h): a copy of what h holds."""

    def __call__(self, target):
        if target is None or isinstance(target, (bool, int, float, str, Live, Handle)):
            return target  # plain values are always copied; a handle is already live
        return Live(target)

    def value(self, target):
        if type(target) is Live:
            target = target.target
        if type(target) is Handle:
            return target._omnic_use("value")
        return json.loads(json.dumps(clean_shared(target, root="live.value(...)", copy=True)))

    def __repr__(self):
        return "<Omnic: live>"


live = _LiveFunction()


def _path_text(path, root="shared"):
    text = root
    for part in path:
        text += "[" + (json.dumps(part) if isinstance(part, str) else str(part)) + "]"
    return text


def clean_shared(value, path=(), open_ids=None, root="shared", copy=False):
    """Return a JSON-safe copy of a shared value or raise SharedError.

    `root` names the value in messages; it is "shared" for shared data and a
    phrase such as "argument 1 of javascript.show" for values in a call.
    A live object becomes its handle, unless `copy` asks for its contents.
    """
    open_ids = set() if open_ids is None else open_ids
    where = _path_text(path, root)
    if value is None or isinstance(value, (bool, str)):
        if isinstance(value, str) and any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise SharedError(where + " contains text that is not valid Unicode.")
        return value
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise SharedError(
                "%s is %d, which is too large to share exactly; whole numbers must be "
                "between -(2**53 - 1) and 2**53 - 1." % (where, value)
            )
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SharedError("%s is %r; only finite numbers can be shared." % (where, value))
        if value.is_integer() and abs(value) > MAX_SAFE_INTEGER:
            raise SharedError(
                "%s is %r, which is too large to share exactly; whole numbers must be "
                "between -(2**53 - 1) and 2**53 - 1." % (where, value)
            )
        return value
    if isinstance(value, numbers.Integral):
        # Whole numbers of libraries (numpy.int64, for example) are whole numbers.
        return clean_shared(int(value), path, open_ids, root)
    if isinstance(value, numbers.Real) and not isinstance(value, float):
        # Other fractional numbers only if a float holds exactly the same value.
        number = float(value)
        if number != value:
            raise SharedError("%s is %r (%s), which a shared number cannot hold exactly."
                              % (where, value, type(value).__name__))
        return clean_shared(number, path, open_ids, root)
    ref = None if copy else live_ref(value)
    if ref is not None:
        return ref
    if type(value) is Live:
        value = value.target
    if isinstance(value, (list, tuple, dict)):
        if len(path) >= MAX_DEPTH:
            raise SharedError("%s is nested more than %d levels deep." % (where, MAX_DEPTH))
        if id(value) in open_ids:
            raise SharedError(where + " contains itself; circular data cannot be shared.")
        open_ids.add(id(value))
        try:
            if isinstance(value, dict):
                if HANDLE_KEY in value:
                    raise SharedError(
                        "%s has the key %r, which Omnic keeps for live handles. "
                        "Use live(...) to share an object, or another key name." % (where, HANDLE_KEY)
                    )
                result = {}
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise SharedError(
                            "%s has the key %r (%s); shared dictionary keys must be text."
                            % (where, key, type(key).__name__)
                        )
                    if not key.isascii():
                        try:
                            key.encode("utf-8")
                        except UnicodeEncodeError:
                            raise SharedError(where + " has a key that is not valid Unicode.") from None
                    if type(key) is not str:  # a subclass of text travels as plain text
                        key = str.__str__(key)
                    if key in result:
                        raise SharedError("%s has the key %r twice." % (where, key))
                    result[key] = clean_shared(item, path + (key,), open_ids, root)
                return result
            return [clean_shared(item, path + (i,), open_ids, root) for i, item in enumerate(value)]
        finally:
            open_ids.discard(id(value))
    raise SharedError(
        "%s is a %s, which cannot be shared. Use text, numbers, booleans, None, "
        "lists, or dictionaries with text keys." % (where, type(value).__name__)
    )


# ----- running blocks -------------------------------------------------------------

namespace = {"__name__": "__main__", "__builtins__": __builtins__}


def describe_failure(error, file, first_line):
    """Build the protocol `error` object for an exception from user code."""
    frames = [
        {"line": frame.lineno, "function": "" if frame.name == "<module>" else frame.name}
        for frame in traceback.extract_tb(error.__traceback__)
        if frame.filename == file and frame.lineno
    ]
    line = frames[-1]["line"] if frames else first_line
    column = None
    if isinstance(error, SyntaxError) and error.filename == file and error.lineno:
        line = error.lineno
        column = error.offset if error.offset and error.offset > 0 else None
        message = "SyntaxError: " + (error.msg or "invalid syntax")
    elif isinstance(error, SystemExit):
        return {
            "kind": "exit",
            "message": "The block asked Python to exit (status %r). Omnic stops the program here."
            % (error.code,),
            "line": line,
            "trace": frames,
        }
    else:
        message = "".join(traceback.format_exception_only(type(error), error)).strip()
    result = {"kind": "runtime", "message": message, "line": line, "trace": frames}
    if column:
        result["column"] = column
    return result


def run_block(request):
    global _current_id, _crossing, _in_block, _baseline
    _current_id = request["id"]
    file = request["file"]
    first_line = request["line"]
    namespace["__file__"] = file
    namespace["shared"] = keep_types(namespace.get("shared"), request["store"])
    if request.get("_handles"):
        namespace["shared"] = revive(namespace["shared"])
    try:
        with _names_lock:
            _in_block = True
            _crossing = request.get("exports", ())
            _baseline = request.get("versions", {})
            apply_imports(request)
        # Leading blank lines make Python report original file line numbers.
        code = compile("\n" * (first_line - 1) + request["code"], file, "exec", dont_inherit=True)
        exec(code, namespace)
    except BaseException as error:  # includes SystemExit and KeyboardInterrupt
        failure = describe_failure(error, file, first_line)
        flush_output()
        send({"event": "result", "id": _current_id, "ok": False, "error": failure})
        return
    flush_output()
    try:
        store = namespace.get("shared")
        if not isinstance(store, dict):
            raise SharedError(
                "`shared` must stay a dictionary, but it is now a %s." % type(store).__name__
            )
        store = clean_shared(store)
    except SharedError as error:
        send({
            "event": "result", "id": _current_id, "ok": False,
            "error": {"kind": "shared", "message": str(error), "line": first_line},
        })
        return
    result = {"event": "result", "id": _current_id, "ok": True, "store": store}
    with _names_lock:
        result.update(collect_exports())
        _in_block = False
    send(result)


# ----- keeping types when a value comes back ------------------------------------
#
# Other languages have fewer types (JavaScript has one kind of number and no
# tuple), so a value that arrives is compared with the one Python already holds.


def same_value(old, new):
    """Does `new`, just decoded from JSON, say the same thing as `old`?"""
    if isinstance(old, bool) or isinstance(new, bool):
        return old is new
    if isinstance(old, (int, float)):
        if not isinstance(new, (int, float)) or old != new:
            return False
        return isinstance(old, float) or not isinstance(new, float)
    if isinstance(old, str):
        return isinstance(new, str) and old == new
    if isinstance(old, (list, tuple)):
        return isinstance(new, list) and len(old) == len(new) and all(map(same_value, old, new))
    if isinstance(old, dict):
        return (isinstance(new, dict) and old.keys() == new.keys()
                and all(same_value(item, new[key]) for key, item in old.items()))
    if isinstance(old, numbers.Real):
        # A library number (numpy.int64, for example) that came back unchanged
        # stays what it was.
        return isinstance(new, (int, float)) and not isinstance(new, bool) and old == new
    return old is None and new is None


# Types for which `==` alone says "same value, same type".
_EXACT = {int, str, type(None)}


def keep_types(old, new):
    """`new`, with floats, tuples and key order taken from `old` where they apply."""
    if type(old) is list and type(new) is list:
        # Quick answers for long plain lists, without a Python-level loop.
        kinds, new_kinds = set(map(type, old)), set(map(type, new))
        if kinds <= _EXACT and new_kinds <= _EXACT:
            return old if old == new else new
        if kinds == {float} and new_kinds <= {int, float}:
            floats = list(map(float, new))
            return old if old == floats else floats
    if same_value(old, new):
        return old
    if isinstance(old, float) and type(new) is int:
        return float(new)
    if isinstance(old, dict) and isinstance(new, dict):
        keys = [key for key in old if key in new] + [key for key in new if key not in old]
        return {key: keep_types(old[key], new[key]) if key in old else new[key] for key in keys}
    if isinstance(old, (list, tuple)) and isinstance(new, list):
        # A list that held only floats keeps holding floats, even new items.
        floats = bool(old) and all(type(item) is float for item in old)
        result = []
        for index, item in enumerate(new):
            if floats and type(item) is int:
                item = float(item)
            elif index < len(old):
                item = keep_types(old[index], item)
            result.append(item)
        return result
    return new


# ----- plain variables shared with the other language ---------------------------------

_last = {}  # name -> JSON text last sent or received (or a marker when there is no value to send)
_held = {}  # name -> the object that text came from, to tell "changed" from "replaced"
_GONE = ("deleted",)

# Protect snapshots, never a function call, a wait or a pipe write. Calls can
# nest, and several Python threads can finish calls in a different order.
_names_lock = threading.RLock()
_crossing = ()
_in_block = False
_baseline = {}  # versions at block start, even for names we only write
_versions = {}  # latest change observed here, per name
_replaced = {}  # version that created this object
_peer = {}      # versions the other worker has confirmed
_reported = {}  # versions Omnic has, independently of the other worker
_problems = {}  # still unshareable, even if an earlier report mentioned it


def _text(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def apply_imports(request):
    """Set the variables the other language changed.

    A name in `in_place` was changed, not replaced, so the list or dictionary
    Python already has is updated: other Python names for it see the change.
    `same` lists names that are one object in the other language.
    """
    versions = request.get("versions", {})
    imports = request.get("imports", request.get("names", {}))
    for name in imports if "imports" in request else versions:
        _peer[name] = max(versions[name], _peer.get(name, 0))
    applied = set()
    rebound = set()
    for name, value in imports.items():
        version = versions[name]
        previous = _versions.get(name, 0)
        if version <= previous:
            continue  # a late answer or a block prepared before a callback
        replaced = request["replaced"][name]
        in_place = previous >= replaced
        old = namespace.get(name)
        new = keep_types(old, value) if name in namespace else value
        text = _text(new)  # decoded data, so no need to check it again
        if request.get("_handles"):
            new = revive(new)
        if in_place and isinstance(old, list) and isinstance(new, list):
            if new is not old:
                old[:] = new
        elif in_place and isinstance(old, dict) and isinstance(new, dict):
            if new is not old:
                old.clear()
                old.update(new)
        else:
            if new is old and isinstance(old, (list, dict)):
                new = old.copy()  # replaced over there, so a new object here too
            namespace[name] = new
            rebound.add(name)
        _held[name] = namespace[name]
        _last[name] = text
        applied.add(name)
        _versions[name], _replaced[name] = version, replaced
        _problems.pop(name, None)
        if "imports" in request:
            _reported[name] = version
    for group in request.get("same") or ():
        if not applied.intersection(group):
            continue
        if any(name not in _held or _versions[name] > versions.get(name, _versions[name])
               for name in group):
            continue
        # If b = a, keep a (and its other local aliases) intact.
        first = next((name for name in group if name not in rebound), group[0])
        for name in group:
            namespace[name] = _held[name] = namespace[first]


def snapshot(wanted):
    """Give each newly observed local change a version, without sending it."""
    names, unshared, in_place, objects = {}, {}, [], {}
    for name in wanted:
        if name not in namespace:
            if name in _last and _last[name] != _GONE:
                _last[name] = _GONE
                _held.pop(name, None)
                unshared[name] = {"type": "deleted", "message": name + " was deleted."}
            continue
        value = namespace[name]
        try:
            clean = clean_shared(value, root=name)
        except SharedError as error:
            _held.pop(name, None)
            marker = ("cannot cross", id(value))
            if _last.get(name) != marker:
                _last[name] = marker
                kind = "function" if callable(value) and not isinstance(value, type) else type(value).__name__
                unshared[name] = {"type": kind, "message": str(error)}
            continue
        text = _text(clean)
        container = isinstance(value, (list, dict))
        same_object = name in _held and _held[name] is value
        replaced = container and name in _held and not same_object
        if _last.get(name) != text or replaced:
            _last[name] = text
            names[name] = clean
            if container and same_object:
                in_place.append(name)
        _held[name] = value
        if container:
            objects.setdefault(id(value), []).append(name)
    same = [group for group in objects.values() if len(group) > 1]
    for name in names.keys() | unshared.keys():
        # Each change advances one round. Python uses even versions and
        # JavaScript odd ones, so independent writes have a stable tie-break.
        previous = max(_versions.get(name, 0), _baseline.get(name, 0))
        _versions[name] = (previous // 2 + 1) * 2
        if name not in in_place:
            _replaced[name] = _versions[name]
        _problems.pop(name, None)
    _problems.update(unshared)
    return names, unshared, in_place, same


def collect_exports(for_call=False):
    """Report only changes the chosen recipient has not seen."""
    names, unshared, in_place, same = snapshot(_crossing)
    if for_call and _problems:
        name = next(iter(_problems))
        raise SharedError("Cannot share `%s` at this call: %s" % (name, _problems[name]["message"]))

    known = _peer if for_call else _reported
    for name, version in _versions.items():
        if version > known.get(name, 0) and name not in names:
            if name in _problems:
                unshared[name] = _problems[name]
            else:
                names[name] = json.loads(_last[name])
    fields = {"names": names, "versions": dict(_versions), "replaced": dict(_replaced), "same": same}
    if not for_call:
        _reported.update(_versions)
        fields.update(unshared=unshared, in_place=in_place,
                      both=[k for k, v in _versions.items() if _peer.get(k) == v])
    return fields


def receive_changes(message, *, answer=False):
    """Apply a call before running it, or an answer before resuming its caller."""
    if not message.get("versions"):
        return
    report = None
    with _names_lock:
        # A thread may have written since we last sent a message. Compare
        # that write too, before an incoming value can overwrite it.
        if message.get("names"):
            snapshot(message["names"])
        apply_imports(message)
        if answer and not _in_block:
            # A timer or server may call after the last block of the file.
            report = collect_exports()
    if report and (report["names"] or report["unshared"]):
        send(dict(report, event="names"))


# ----- calls between languages ------------------------------------------------------

_program_file = "<omnic>"
_call_ids = itertools.count(1)
_waiting = {}  # call id -> [event for a background thread or None, reply]


class PeerError(Exception):
    """A function in another language failed, or could not be called."""


# Blocks, function calls and uses of live objects share the Python main
# thread. A library such as sqlite3 can require the thread that created it.
_main_work = queue.SimpleQueue()  # ("run", request), ("call", ticket), ("wake", None) or ("end", None)
_held_back = collections.deque()  # main-thread work taken out of turn, done next


def next_main_work():
    return _held_back.popleft() if _held_back else _main_work.get()


def serve_waiting_calls():
    """Serve calls sent before the next block, including unawaited ones."""
    later = []
    # Do not let a continuous stream of new requests starve the block.
    for _ in range(len(_held_back) + _main_work.qsize()):
        try:
            kind, request = _held_back.popleft() if _held_back else _main_work.get_nowait()
        except (IndexError, queue.Empty):
            break
        if kind == "call":
            serve_call(request)
        elif kind != "wake":
            later.append((kind, request))
    _held_back.extend(later)


def call_out(language, request, what):
    """Send a call to another language, wait for the answer and give it back.

    `request` has `name` and `args`, and for the use of a live object also
    `handle` and `use`.
    """
    global _occupant
    if _crossing:
        with _names_lock:
            request.update(collect_exports(for_call=True))
    call_id = next(_call_ids)
    on_main = threading.current_thread() is threading.main_thread()
    # The main thread already wakes on its queue. Only background callers
    # need a separate event of their own.
    entry = [None if on_main else threading.Event(), None]
    _waiting[call_id] = entry
    flush_output()
    request["call"] = call_id
    with _links_lock:
        link = _links.get(language)
        if link is not None:
            link.calls[call_id] = what
    if link is None:
        request.update(event="call", target=language)
        send(request)
    else:
        request["op"] = "call"
        if link.yield_until:
            link.resume.set()  # this call may need a callback before it returns
        try:
            link.send(request)
        except (OSError, ValueError):
            drop_link(link)
    if on_main:
        # JavaScript can need another Python call to answer this one.
        # Serve it here, on this same thread, without starting another block.
        # While it waits, the block or call that is waiting is not "stuck";
        # its clock starts again when the answer comes.
        waiting_for, _occupant = _occupant, None
        try:
            while entry[1] is None:
                kind, work = _main_work.get()
                if kind == "call":
                    serve_call(work)
                elif kind != "wake":
                    _held_back.append((kind, work))
        finally:
            _occupant = waiting_for and (time.monotonic(), waiting_for[1])
    else:
        entry[0].wait()
    reply = _waiting.pop(call_id)[1]
    if _crossing:
        receive_changes(reply, answer=True)
    if not reply["ok"]:
        raise PeerError(reply["error"]["message"])
    if reply.get("_handles"):
        reply["value"] = revive(reply["value"])
    return reply


class Peer:
    """Another language, as seen from Python: `javascript.name(arguments)`.

    The call goes straight to the other runtime over the direct channel once it
    is connected, and through Omnic otherwise; either way the function runs
    there and what it returns comes back. Arguments and results are copied, and
    must be values that can be shared.
    """

    def __init__(self, language):
        self._language = language

    def __repr__(self):
        return "<Omnic: functions of %s>" % self._language

    def __getattr__(self, function):
        if function.startswith("_"):
            raise AttributeError(function)
        language = self._language

        def call(*arguments):
            cleaned = [
                clean_shared(value, root="argument %d of %s.%s" % (position, language, function))
                for position, value in enumerate(arguments, start=1)
            ]
            return call_out(language, {"name": function, "args": cleaned},
                            "%s.%s" % (language, function))["value"]

        call.__name__ = function
        return call


def use_name(ref, name):
    """What a use of a live object is called in messages."""
    owner = {"python": "Python", "javascript": "JavaScript"}.get(ref["owner"], ref["owner"])
    return ("%s of " % name if name else "") + "a live %s object" % owner


def answer_value(value, what):
    """A value that leaves this program: a copy, or a handle if it cannot be copied."""
    try:
        return clean_shared(value, root="the value of " + what)
    except SharedError:
        if value is None or isinstance(value, (bool, int, float, str, list, tuple, dict)):
            raise
        return own(value)


def serve_use(request):
    """Read, change, call or copy one of this program's live objects (main thread)."""
    ref, use, name = request["handle"], request["use"], request["name"]
    what = use_name(ref, name)
    target = _owned.get(ref[HANDLE_KEY], _owned)
    reply = None
    try:
        if _crossing:
            receive_changes(request)
        if target is _owned:
            raise LookupError("The live Python object does not exist.")
        arguments = revive(request["args"]) if request.get("_handles") else request["args"]
        if use == "get":
            value = getattr(target, name)
            if callable(value) and not isinstance(value, type):
                reply = {"ok": True, "value": None, "callable": True}
        elif use == "set":
            setattr(target, name, arguments[0])
            value = None
        elif use == "call":
            value = (getattr(target, name) if name else target)(*arguments)
        else:
            value = None
            reply = {"ok": True, "value": clean_shared(target, root="live.value(...)", copy=True)}
    except SharedError as error:
        reply = {"ok": False, "error": {"message": str(error)}}
    except BaseException as error:
        failure = describe_failure(error, _program_file, None)
        where = " (line %d)" % failure["line"] if failure.get("line") else ""
        reply = {"ok": False, "error": {"message": "%s failed%s: %s" % (what, where, failure["message"])}}
    if reply is None:
        try:
            reply = {"ok": True, "value": answer_value(value, what)}
        except SharedError as error:
            reply = {"ok": False, "error": {"message": str(error)}}
    answer(request, reply)


def handle_call(request):
    """Run one of this program's Python functions for another language."""
    name = request["name"]
    if _crossing:
        receive_changes(request)
    function = namespace.get(name)
    if not callable(function):
        reply = {"ok": False, "error": {"message": "Python has no function named `%s`." % name}}
    else:
        try:
            arguments = revive(request["args"]) if request.get("_handles") else request["args"]
            value = function(*arguments)
        except BaseException as error:
            # Includes a failure further down a chain of calls: each step adds
            # its own function and line.
            failure = describe_failure(error, _program_file, None)
            where = " (line %d)" % failure["line"] if failure.get("line") else ""
            reply = {"ok": False, "error": {
                "message": "python.%s failed%s: %s" % (name, where, failure["message"])}}
        else:
            try:
                value = clean_shared(value, root="the value returned by python.%s" % name)
                reply = {"ok": True, "value": value}
            except SharedError as error:
                reply = {"ok": False, "error": {"message": str(error)}}
    answer(request, reply)


def answer(request, reply):
    """Send the answer to a call back the way the call came."""
    if _pending_parts:  # most calls returned without printing
        flush_output()
    if _crossing:
        try:
            with _names_lock:
                reply.update(collect_exports(for_call=True))
        except SharedError as error:
            reply = {"ok": False, "error": {"message": str(error)}}
    send_answer(request, reply)


def send_answer(request, reply):
    """A timeout can answer without reading or changing the user's variables."""
    link = request.get("link")
    if link is None:
        reply.update({"event": "returned", "call": request["call"]})
        send(reply)
    else:
        reply.update({"op": "returned", "call": request["call"]})
        try:
            link.send(reply)
        except (OSError, ValueError):
            pass  # the caller has gone


# Each ticket can be claimed exactly once: by the main thread to run it, or
# by the timer to reject it. Neither runs code or writes while holding the
# queue lock. In particular, a rejected call must never run when a block ends.
# Only a running block can make a call give up: a call that waits behind
# other calls waits its turn, as in plain Python. OMNIC_CALL_WAIT_SECONDS
# changes the limit (tests use a short one).
def _wait_limit():
    try:
        seconds = float(os.environ.get("OMNIC_CALL_WAIT_SECONDS") or 30)
    except ValueError:
        return 30.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 30.0


CALL_WAIT_SECONDS = _wait_limit()
_tickets = itertools.count()
_pending = collections.OrderedDict()  # ticket -> (deadline, request, block line at arrival)
_pending_lock = threading.Lock()
_block_line = None
# What the main thread is doing right now, and since when: (start, description)
# for a block or a call, None when it is idle or waiting for another language
# (it serves calls while it waits). Only an occupant that has run longer than
# CALL_WAIT_SECONDS makes a queued call give up; a queue of short calls never does.
_occupant = None


class occupy:
    """Mark the main thread busy with a block or a call while the `with` runs."""

    def __init__(self, description):
        self.description = description

    def __enter__(self):
        global _occupant
        self.outer, _occupant = _occupant, (time.monotonic(), self.description)

    def __exit__(self, *problem):
        global _occupant
        _occupant = self.outer


def start_call(request):
    """Queue the request in arrival order. The reader must never wait for I/O."""
    with _pending_lock:
        ticket = next(_tickets)
        _pending[ticket] = (time.monotonic() + CALL_WAIT_SECONDS, request, _block_line)
        _main_work.put(("call", ticket))


def refuse_busy(request, busy):
    message = ("Python could not start this call within %d seconds. Its main thread is busy "
               "running %s. Let it finish, or move blocking work to a separate thread."
               % (round(CALL_WAIT_SECONDS), busy))
    send_answer(request, {"ok": False, "error": {"message": message}})


def serve_call(ticket):
    with _pending_lock:
        entry = _pending.pop(ticket, None)
    if entry is None:
        return  # the timer already refused it
    deadline, request, line = entry
    with occupy("the Python function `%s`" % request.get("name", "?")):
        if "handle" in request:
            serve_use(request)
        else:
            handle_call(request)
    return request.get("link")


def expire_calls():
    """One timer for all queued calls, even when a block never returns.

    A queued call gives up when it has waited CALL_WAIT_SECONDS AND the block
    or call now running on the main thread has run that long too. So a queue
    of short calls never gives up, and a stuck block or call cannot hang the
    calls behind it. Tickets keep their arrival order; nothing is re-queued.
    """
    while True:
        refused = []
        with _pending_lock:
            now = time.monotonic()
            occupant = _occupant
            wake = now + CALL_WAIT_SECONDS
            if occupant is not None:
                stuck_at = occupant[0] + CALL_WAIT_SECONDS
                for ticket, (deadline, request, _) in list(_pending.items()):
                    give_up = max(deadline, stuck_at)
                    if give_up <= now:
                        del _pending[ticket]
                        refused.append(request)
                    else:
                        wake = min(wake, give_up)
        for request in refused:
            refuse_busy(request, occupant[1])
        del refused  # do not retain potentially large arguments while idle
        time.sleep(max(wake - time.monotonic(), 0.01))


# ----- the direct channel ------------------------------------------------------------
# Calls and their answers can travel straight to the other runtime instead of
# through Omnic. This program listens; the other one connects and proves itself
# with the secret of this run. Blocks, output and errors still go through Omnic.

GREETING_SECONDS = 5.0

# Both workers speak UTF-8. Reuse the JSON codecs rather than constructing
# an encoder or detecting a text encoding on every short call.
_encode_message = json.JSONEncoder(ensure_ascii=True, allow_nan=False).encode
_decode_message = json.JSONDecoder().decode


class Link:
    """A connected runtime."""

    def __init__(self, language, connection):
        self.language = language
        self.connection = connection
        self.calls = {}  # our call id -> description, while unanswered
        self._writing = threading.Lock()
        self.reading = threading.Lock()
        self.parts = []
        self.pending_read = None
        self.yield_until = 0.0
        self.failed = False
        self.resume = threading.Event()

    def read(self, on_main):
        # Windows named pipes only. Start one read, not a poll and a read.
        # If the main thread runs out of time, leave that very same read
        # for the reader thread. Cancelling could lose a racing message.
        import _winapi

        if self.pending_read is None:
            self.pending_read, _ = _winapi.ReadFile(self.connection.fileno(), 8192, overlapped=True)
        read = self.pending_read
        if on_main and _winapi.WaitForSingleObject(read.event, 1) == _winapi.WAIT_TIMEOUT:
            return None
        self.pending_read = None
        _, error = read.GetOverlappedResult(True)
        if error not in (0, _winapi.ERROR_MORE_DATA):
            raise OSError(error, "Could not read the direct channel")
        return read.getbuffer()

    def send(self, message):
        message["seen"] = _outputs_sent
        data = (_encode_message(message) + "\n").encode("ascii")
        with self._writing:
            self.connection.send_bytes(data)


_links = {}  # language -> Link
_links_lock = threading.Lock()  # guards _links, every Link.calls and the two below
_links_changed = threading.Condition(_links_lock)
_queued = collections.Counter()  # language -> calls received from its link so far
_ended = set()  # languages whose link is gone


def greeting(connection):
    """The language of a caller that knows the secret, or None."""
    if not connection.poll(GREETING_SECONDS):
        return None
    words = connection.recv_bytes(256).split()
    if len(words) != 2 or not hmac.compare_digest(words[0], _link_secret.encode("ascii")):
        return None
    return words[1].decode("ascii", "replace")


def serve_link(listener):
    while True:
        try:
            connection = listener.accept()
        except OSError:
            return
        try:
            language = greeting(connection)
            if language is None:
                connection.close()
            else:
                read_link(Link(language, connection))
        except (EOFError, OSError):
            pass


def read_link(link):
    """Read the other runtime's calls and answers until it goes away.

    After the welcome, this thread must never write to the link or the
    protocol pipe, or wait for anything that does: the other runtime relies on
    the link always being read.
    """
    link.send({"op": "welcome"})  # before anything else can share the link
    with _links_lock:
        _links[link.language] = link
    try:
        while True:
            with link.reading:
                if link.failed:
                    break
                link.resume.clear()
                read_messages(link)
            # Give an idle main thread a chance to read the next call itself.
            # If a function blocks, resume reading independently so callbacks,
            # writes and the busy-call timer can all make progress.
            while (remaining := link.yield_until - time.monotonic()) > 0:
                if link.resume.wait(remaining):
                    break
    except (EOFError, OSError, ValueError):
        pass
    finally:
        drop_link(link)


def read_next_call(link):
    """After a direct call, save a thread wake-up for the next one in a burst."""
    if not link.reading.acquire(blocking=False):
        return  # the reader already took over
    try:
        if link.failed or _held_back or not _main_work.empty():
            link.resume.set()
            return
        read_messages(link, on_main=True)
        if not link.yield_until:
            link.resume.set()
    except (EOFError, OSError, ValueError):
        link.failed = True
        link.resume.set()
    finally:
        link.reading.release()


def read_messages(link, on_main=False):
    """Both readers use the same framing, ticket queue and timeout rules."""
    chunk = link.read(on_main)
    link.yield_until = 0.0
    if chunk is None:
        return
    # Most reads are one whole JSON line. Keep fragments as bytes:
    # a large message can split even in the middle of a character.
    if not link.parts and chunk.endswith(b"\n") and chunk.count(b"\n") == 1:
        lines = (chunk,)
    else:
        link.parts.append(chunk)
        if b"\n" not in chunk:
            return
        *lines, rest = b"".join(link.parts).split(b"\n")
        link.parts = [rest] if rest else []
    for line in lines:
        message = _decode_message(line.decode("utf-8"))
        if _HANDLE_BYTES in line:
            message["_handles"] = True
        if message["seen"]:  # no output yet, so nothing to order
            note_seen(link.language, message["seen"])
        if message["op"] == "call":
            message["link"] = link
            # Only yield for a single call with an idle main thread. Keep
            # draining the pipe while a block runs or calls are backing up.
            if len(lines) == 1 and _occupant is None and _main_work.empty():
                link.yield_until = time.monotonic() + 0.003
            start_call(message)
            with _links_changed:
                _queued[link.language] += 1
                _links_changed.notify_all()
        elif message["op"] == "returned":
            with _links_lock:
                link.calls.pop(message["call"], None)
            answered(message)


def drop_link(link):
    """The link is gone: fail the calls that were waiting for it."""
    with _links_lock:
        if _links.get(link.language) is link:
            del _links[link.language]
        lost, link.calls = link.calls, {}
        _ended.add(link.language)
        _links_changed.notify_all()
    for call_id, what in lost.items():
        answered({"call": call_id, "ok": False,
                  "error": {"message": "`%s` did not finish: its runtime stopped." % what}})


def wait_for_calls(wanted):
    """Until as many calls as these runtimes sent directly have been queued.

    Without this, the next block could run before a call that the block before
    it made, and did not wait for, has even arrived. Omnic's time limit for the
    block covers a call that never comes.
    """
    with _links_changed:
        _links_changed.wait_for(lambda: all(
            _queued[language] >= count or language in _ended
            for language, count in wanted.items()
        ))


def answered(reply):
    entry = _waiting.get(reply["call"])
    if entry is not None:
        entry[1] = reply
        if entry[0] is None:
            _main_work.put(("wake", None))
        else:
            entry[0].set()


def open_link():
    """Listen for the other runtime. False if calls must go through Omnic."""
    if not _link_address:
        return False
    try:
        from multiprocessing.connection import Listener

        listener = Listener(_link_address, "AF_PIPE")
    except (ImportError, OSError, ValueError):
        return False
    threading.Thread(target=serve_link, args=(listener,), name="omnic-link", daemon=True).start()
    return True


def finish():
    """No more blocks will come. Say "drained" once the program's threads are done.

    Like an ordinary Python program, an Omnic program keeps running while a
    normal (non-daemon) thread is alive, for example a web server started with
    threading. Waiting happens in a helper thread so this worker stays able to
    receive "exit".
    """
    def wait():
        me = threading.current_thread()
        while True:
            others = [
                thread for thread in threading.enumerate()
                if thread is not me and thread is not threading.main_thread() and not thread.daemon
            ]
            if not others:
                break
            for thread in others:
                thread.join()
        flush_output()
        send({"event": "drained"})

    threading.Thread(target=wait, name="omnic-finish", daemon=True).start()


def main():
    program_dir = None
    # sys.path[0] is this worker's folder; blocks should import from the
    # program's folder instead, like a normal script would.
    if sys.path and os.path.abspath(sys.path[0]) == os.path.dirname(os.path.abspath(__file__)):
        del sys.path[0]
    sys.stdout = CapturedStream("stdout")
    sys.stderr = CapturedStream("stderr")
    sys.stdin = NoInput()
    send({
        "event": "ready",
        "protocol": PROTOCOL_VERSION,
        "runtime": "Python " + sys.version.split()[0],
        "link": open_link(),
    })
    namespace["live"] = live
    for language in filter(None, os.environ.pop("OMNIC_PEERS", "").split(",")):
        namespace[language] = Peer(language)

    # Requests are read in their own thread, so that while a block runs (or
    # waits for another language) this worker can still take calls and answers.

    def read_requests():
        # This thread must never write to the protocol pipe, or wait for anything
        # that does. Omnic relies on this input always being read: that is what
        # lets it pass calls straight on without the two runtimes blocking each
        # other (`reads_while_writing`).
        while True:
            raw = _protocol_in.readline()
            if not raw:
                break
            request = json.loads(raw.decode("utf-8"))
            if _HANDLE_BYTES in raw:
                request["_handles"] = True
            op = request.get("op")
            if op == "exit":
                break
            if op == "run":
                _main_work.put(("run", request))
            elif op == "finish":
                finish()
            elif op == "call":
                start_call(request)
            elif op == "returned":
                answered(request)
        _main_work.put(("end", None))

    threading.Thread(target=read_requests, name="omnic-requests", daemon=True).start()
    threading.Thread(target=expire_calls, name="omnic-call-timer", daemon=True).start()
    global _program_file, _block_line
    while True:
        kind, request = next_main_work()
        if kind == "end":
            break
        if kind == "call":
            link = serve_call(request)
            if link is not None:
                read_next_call(link)
            continue
        if kind == "wake":
            continue
        if program_dir is None:
            _program_file = request["file"]
            program_dir = os.path.dirname(os.path.abspath(request["file"]))
            sys.path.insert(0, program_dir)
            sys.argv = [request["file"]]
        if "wait" in request:
            wait_for_calls(request["wait"])
        serve_waiting_calls()
        _block_line = request["line"]
        try:
            with occupy("the block in %s starting at line %d" % (_program_file, request["line"])):
                run_block(request)
        finally:
            _block_line = None


if __name__ == "__main__":
    main()
    flush_output()
    # Omnic said "exit" (or went away). Threads the program started must not
    # keep this process alive.
    os._exit(0)
