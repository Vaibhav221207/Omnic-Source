"""The language-adapter interface.

Everything Omnic knows about one language lives in one adapter. The core
(reading files, finding statement boundaries, choosing languages, running
blocks) only talks to the classes in this file, so adding a language means
writing an adapter, not changing the core.

The interface is described for adapter authors in docs/ADAPTERS.md. Keep that
document in step with this file.
"""

from __future__ import annotations

import queue
import secrets
import sys
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from omnic.ordering import OutputOrder

# A function the engine hands to a worker so it can pass on program output
# while a block is still running. Arguments: stream ("stdout" or "stderr"), text.
OutputSink = Callable[[str, str], None]


@dataclass(frozen=True)
class RuntimeStatus:
    """Whether the program that runs or compiles a language is installed."""

    available: bool
    executable: str | None = None
    version: str | None = None
    problem: str | None = None  # what is wrong, in plain words
    hint: str | None = None  # what the user can do about it


@dataclass(frozen=True)
class SyntaxCheck:
    """The result of asking a language "is this text complete, valid code?"."""

    ok: bool
    # True when the text is the beginning of valid code and more lines could
    # complete it (an open bracket, an `if` without its body, ...).
    incomplete: bool = False
    message: str | None = None
    line: int | None = None  # 1-based line inside the checked text
    column: int | None = None  # 1-based column, when the parser reports one
    # False when the text plainly was never meant as this language (Python
    # code shown to the HTML adapter). Such failures are left out of messages.
    relevant: bool = True
    # True when the text was certainly meant as this language although it is
    # not valid (it starts with an HTML tag, say). Other languages' complaints
    # about the same text are then left out of messages.
    claimed: bool = False


@dataclass(frozen=True)
class Evidence:
    """One local reason to think a statement belongs to this adapter's language.

    `strength` is a label, not a probability:
    * "strong": the statement would fail in a language without this feature;
    * "likely": a clue about intent that is usually right, such as `// 2`
      reading as division rather than as a comment holding only `2`;
    * "hint": a style clue only, such as a trailing semicolon.
    "likely" and "hint" are used only by the predictor, which marks every
    statement it decides as predicted.
    """

    strength: str
    reason: str


@dataclass(frozen=True)
class Analysis:
    """What an adapter can tell about a piece of text without running it."""

    syntax: SyntaxCheck
    # Top-level names the text needs to exist already when it runs. Leave a
    # name out when unsure: a name listed here by mistake can wrongly rule
    # the language out.
    reads: frozenset[str] = frozenset()
    # Top-level names the text may create. Add a name when unsure.
    writes: frozenset[str] = frozenset()
    # The part of `writes` bound by `def`, `class`, `function` and imports.
    # Those values can never cross to another language, so unlike a plain
    # variable they still prove which language a name belongs to.
    local_writes: frozenset[str] = frozenset()
    # Names used inside function bodies and other code that runs later, if at
    # all. They do not have to exist yet, but they show which language uses a
    # name. Include a name when unsure.
    deferred_reads: frozenset[str] = frozenset()
    # True when the text can create names Omnic cannot see (star imports,
    # `exec`, `eval`, writing to the global object). Name evidence is then
    # switched off for this language from this point on.
    dynamic_scope: bool = False
    evidence: tuple[Evidence, ...] = ()
    # Plain-language remarks about what the text means in this language when
    # that differs between languages, such as "`//` is floor division".
    notes: tuple[str, ...] = ()
    # Things the user should be told when the text RUNS in this language,
    # because the result may not be what they meant, such as a whole number
    # too big to be exact. Shown as warnings before the program starts.
    warnings: tuple[str, ...] = ()
    # True when the text is valid but holds no code at all (only comments or
    # blank lines). Such text is treated as a comment, not as a statement.
    empty: bool = False
    # Reasons the text would certainly fail when it runs in this language,
    # whatever the data, such as adding text to a number in Python. The
    # language is then ruled out. Leave empty when unsure.
    failures: tuple[str, ...] = ()
    # NAME, when the whole text stores plain data in an attribute of NAME
    # (`NAME.attr = VALUE`) and would certainly fail in this language if NAME
    # held a plain dictionary. Omnic rules the language out only when it can
    # show that NAME does hold one. The VALUE must not call anything. Leave it
    # None when unsure, or when the language can do this to a dictionary.
    fails_on_dict: str | None = None
    # The statement's whole effect as JSON, when it belongs to the small
    # "portable" form described in docs/ADAPTERS.md (setting one shared entry
    # to plain values). When every candidate language reports the same
    # effect, the choice of language cannot change the result, so Omnic does
    # not ask. Leave it None when unsure.
    effect: str | None = None


@dataclass(frozen=True)
class BlockRequest:
    """One block for a worker to run."""

    code: str
    file: str  # original .poly path, used in error messages
    line: int  # line in the original file where `code` starts (1-based)
    store: dict[str, Any]  # current shared data
    # Plain variables that came from the other language and must be set before
    # the block runs, and the names to report back afterwards (see names.py).
    imports: dict[str, Any] = field(default_factory=dict)
    exports: tuple[str, ...] = ()
    # Imported names that were changed rather than replaced, so the object the
    # worker has is updated; and groups of names that are one object.
    in_place: tuple[str, ...] = ()
    same: tuple[tuple[str, ...], ...] = ()
    versions: dict[str, int] = field(default_factory=dict)
    replaced: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class TraceFrame:
    line: int
    function: str = ""


@dataclass(frozen=True)
class BlockError:
    """Why a block did not finish.

    kind: "runtime" (the code raised an error), "shared" (a shared value
    cannot cross runtimes), "exit" (the code asked the runtime to exit),
    "timeout", "interrupted", "crash" (the worker died), or "protocol"
    (the worker sent an invalid reply).
    """

    kind: str
    message: str
    line: int | None = None  # original file line, when known
    column: int | None = None
    trace: tuple[TraceFrame, ...] = ()


@dataclass(frozen=True)
class BlockResult:
    """Exactly one of `store` (success) or `error` (failure) is set."""

    store: dict[str, Any] | None = None
    error: BlockError | None = None
    # Of the requested `exports`: variables whose value changed (name -> value),
    # and variables that exist but cannot cross (name -> {"type", "message"}).
    names: dict[str, Any] = field(default_factory=dict)
    unshared: dict[str, dict[str, str]] = field(default_factory=dict)
    # Of `names`: those whose list or dictionary is the same object as before.
    # And the groups of exported names that refer to one object.
    in_place: tuple[str, ...] = ()
    same: tuple[tuple[str, ...], ...] = ()
    versions: dict[str, int] = field(default_factory=dict)
    replaced: dict[str, int] = field(default_factory=dict)
    both: tuple[str, ...] = ()  # versions already held by both workers

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class Links:
    """Names for the direct channels between the runtimes of one run.

    A channel is a pipe local to this computer. One runtime listens on it, and
    a caller must send `secret` before anything else is read from it.
    """

    prefix: str
    secret: str

    @classmethod
    def for_this_run(cls) -> "Links | None":
        # Tested on Windows only. Elsewhere every call goes through Omnic.
        if sys.platform != "win32":
            return None
        return cls("\\\\.\\pipe\\omnic-" + secrets.token_hex(16), secrets.token_hex(16))

    def address(self, language: str) -> str:
        """Where the runtime of `language` listens, if it does."""
        return f"{self.prefix}-{language}"


@dataclass
class WorkerContext:
    """What the engine gives an adapter when it asks for a worker."""

    file: str  # the .poly file being run
    # A directory that exists only for this run. Adapters that compile or
    # write temporary files must keep them here; Omnic deletes the directory
    # when the run ends, however it ends.
    scratch_dir: Path
    # Set when the user asks to stop. Long waits must check it.
    cancel: threading.Event = field(default_factory=threading.Event)
    # One queue for the messages of every process worker in this run, as
    # (worker, kind, payload). Workers that run in-process can ignore it.
    inbox: "queue.Queue[tuple[Any, str, Any]]" = field(default_factory=queue.Queue)
    # Called with (worker, kind, payload) for a message that is not about the
    # block a worker is waiting for, such as output from another runtime.
    route: Callable[[Any, str, Any], None] | None = None
    # Called from a worker's reader thread with (worker, event) for a call to
    # another language, or its answer, so that it need not wait for the main
    # thread. True means it was passed on; False means it must go through the
    # inbox like any other message. None: everything goes through the inbox.
    relay: Callable[[Any, dict[str, Any]], bool] | None = None
    # Names of the languages in this run whose functions can be called from
    # other languages (see `LanguageAdapter.callable`).
    peers: tuple[str, ...] = ()
    # How runtimes can talk to each other directly. None: only through Omnic.
    links: Links | None = None
    # Keeps the runtimes' output in order when they do (see ordering.py).
    order: OutputOrder = field(default_factory=OutputOrder)
    # Calls sent over those channels, as of each sender's last block:
    # sender -> {receiver: count}. The receiver starts them before its next block.
    sent_directly: dict[str, dict[str, int]] = field(default_factory=dict)


class Worker(ABC):
    """Runs the blocks of one language for one program run."""

    @abstractmethod
    def run_block(self, request: BlockRequest, timeout: float, emit: OutputSink) -> BlockResult:
        """Run one block and return its result.

        Must return within roughly `timeout` seconds; on a timeout it stops
        the block itself and returns a BlockError of kind "timeout". Program
        output goes to `emit` as it appears. Must not raise for errors in the
        user's code.
        """

    def finish(self) -> bool:
        """Called once after the program's last block.

        Return True if the runtime may still have work to do (a server
        listening, a timer waiting) and will report through the inbox when it
        is idle. The default, False, means the worker is done when its last
        block returns.
        """
        return False

    @abstractmethod
    def close(self) -> BlockError | None:
        """Stop the worker and release everything it holds.

        Safe to call more than once. May return an error that surfaced after
        the last block (for example a failure in background work).
        """


class LanguageAdapter(ABC):
    """Describes one language to Omnic."""

    #: Canonical lower-case name, for example "python".
    name: str
    #: Other names accepted in headers and tags, for example ("py",).
    aliases: tuple[str, ...] = ()
    #: Name shown to people, for example "Python".
    display_name: str
    #: The line-comment marker used for inline tags, for example "#".
    #: None for languages whose blocks cannot carry an inline tag (HTML, CSS).
    tag_marker: str | None
    #: One sentence on what must be installed, and which versions.
    requirements: str
    #: True when variables and functions from one block are still there in
    #: the next block of the same language.
    persistent_state: bool = True
    #: True when blocks are compiled before they run. Build output must go
    #: to `WorkerContext.scratch_dir`.
    needs_build: bool = False
    #: True when code in other languages can call this language's functions
    #: while the program runs, and it can call theirs (`python.name(...)`).
    callable: bool = False
    #: True when this language's top-level variables can be carried to the
    #: other languages that have this flag (see names.py). The worker must
    #: then honour `imports` and `exports` in its "run" request.
    shares_names: bool = False
    #: False when the language is used only under its own header. It is then
    #: never a candidate for unlabelled lines, its names are not inline tags,
    #: and a missing runtime affects only its own blocks.
    detectable: bool = True

    @abstractmethod
    def find_runtime(self) -> RuntimeStatus:
        """Find the runtime or compiler and check its version."""

    @abstractmethod
    def analyze(self, code: str) -> Analysis:
        """Check `code` and describe it, without running it."""

    @abstractmethod
    def start_worker(self, context: WorkerContext) -> Worker:
        """Start a worker for one run. Called at most once per run."""

    def starts_statement(self, line: str) -> bool:
        """Does this line, which looks like a comment, start a statement here?

        A line beginning with `#` or `//` is normally skipped as a comment.
        An adapter can claim it, as CSS does for `#header {`. Default: no.
        """
        return False

    def builtin_names(self) -> frozenset[str]:
        """Names that always exist in this language without being defined."""
        return frozenset()

    def close(self) -> None:
        """Release helpers used by `analyze` (for example a checker process)."""

    @property
    def all_names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    @property
    def tag_example(self) -> str | None:
        """A ready-to-paste inline tag, for example "# py"; None if tags are not used."""
        if not self.detectable or self.tag_marker is None:
            return None
        short = min(self.all_names, key=len)
        return f"{self.tag_marker} {short}"
