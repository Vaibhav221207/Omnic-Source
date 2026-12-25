"""Exit codes and error types shared by the whole runner.

The exit codes are part of the documented interface (docs/CLI_INTERFACE.md).
Editors and scripts rely on them, so do not renumber them.
"""

from __future__ import annotations

EXIT_OK = 0
EXIT_BLOCK_FAILED = 1  # a block raised an error while running
EXIT_USAGE = 2  # wrong command-line arguments, unreadable file
EXIT_NOT_RUNNABLE = 3  # syntax errors or unresolved language choices; nothing ran
EXIT_ENVIRONMENT = 4  # a needed runtime is missing or too old; nothing ran
EXIT_TIMEOUT = 5  # a block ran longer than the time limit
EXIT_INTERNAL = 6  # a worker crashed or sent an invalid reply
EXIT_DIFFERENT = 7  # omnic verify: the two sides behave differently on at least one input
EXIT_INCOMPLETE = 8  # omnic verify: something could not be compared faithfully; nothing different found
EXIT_INTERRUPTED = 130  # Ctrl+C or a stop request


class OmnicError(Exception):
    """Base class for errors that Omnic reports without a Python traceback."""


class UsageError(OmnicError):
    """The request itself is wrong: bad option, missing or unreadable file."""


class SharedValueError(OmnicError):
    """A value in `shared` cannot cross between runtimes."""


class ProtocolError(OmnicError):
    """A worker sent a reply that does not follow the worker protocol."""


class WorkerCrashed(OmnicError):
    """A worker process ended before it returned a result."""


class ClassifierError(OmnicError):
    """The optional classifier could not give a usable answer."""
