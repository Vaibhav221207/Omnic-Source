"""Optional classifier for statements that local evidence cannot decide.

This layer is off unless the user passes `--classifier-command`, and
`--offline` switches it off even then. No environment variable enables it.

Omnic 0.1 does not contain a client for any hosted service. Instead, the user
names a command. For each undecided statement Omnic starts that command,
writes one JSON request to its standard input, and reads one JSON answer from
its standard output:

    request:  {"schema": "omnic.classify/1", "statement": "...", "line": 7,
               "candidates": ["python", "javascript"],
               "before": [{"text": "...", "language": "python"}], "after": [...]}
    answer:   {"language": "python", "confidence": 0.93}

The command decides where the text goes. Omnic cannot know whether it uses
the network, which is why `--offline` disables it completely. See
docs/PRIVACY.md.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from typing import Protocol

from omnic.errors import ClassifierError, UsageError

REQUEST_SCHEMA = "omnic.classify/1"
TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class ClassifyRequest:
    statement: str
    line: int
    candidates: tuple[str, ...]
    # Nearby statements as (text, language or None when undecided).
    before: tuple[tuple[str, str | None], ...] = ()
    after: tuple[tuple[str, str | None], ...] = ()

    def to_json(self) -> str:
        return json.dumps({
            "schema": REQUEST_SCHEMA,
            "statement": self.statement,
            "line": self.line,
            "candidates": list(self.candidates),
            "before": [{"text": text, "language": language} for text, language in self.before],
            "after": [{"text": text, "language": language} for text, language in self.after],
        })


@dataclass(frozen=True)
class ClassifyResult:
    language: str
    confidence: float  # the classifier's own figure between 0 and 1


class Classifier(Protocol):
    name: str

    def classify(self, request: ClassifyRequest) -> ClassifyResult:
        """Return a choice, or raise ClassifierError."""


def parse_answer(text: str) -> ClassifyResult:
    """Check a classifier's reply. Shared by the command classifier and tests."""
    try:
        answer = json.loads(text)
    except ValueError:
        raise ClassifierError("the reply was not valid JSON") from None
    if not isinstance(answer, dict):
        raise ClassifierError("the reply was not a JSON object")
    language = answer.get("language")
    confidence = answer.get("confidence")
    if not isinstance(language, str) or not language:
        raise ClassifierError("the reply has no `language` text")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ClassifierError("the reply has no numeric `confidence`")
    if not 0 <= confidence <= 1:
        raise ClassifierError("the reply's `confidence` is not between 0 and 1")
    return ClassifyResult(language=language.lower(), confidence=float(confidence))


def split_command(command: str) -> list[str]:
    """Split a command line into program and arguments without using a shell."""
    try:
        parts = shlex.split(command, posix=(os.name != "nt"))
    except ValueError as error:
        raise UsageError(f"--classifier-command could not be read: {error}") from None
    parts = [
        part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'" else part
        for part in parts
    ]
    if not parts:
        raise UsageError("--classifier-command is empty.")
    return parts


class CommandClassifier:
    """Ask a user-supplied program."""

    def __init__(self, command: str) -> None:
        self.argv = split_command(command)
        self.name = os.path.basename(self.argv[0])

    def classify(self, request: ClassifyRequest) -> ClassifyResult:
        try:
            completed = subprocess.run(
                self.argv,
                input=request.to_json().encode("utf-8"),
                capture_output=True,
                timeout=TIMEOUT_SECONDS,
            )
        except FileNotFoundError:
            raise ClassifierError(f"the command {self.argv[0]!r} was not found") from None
        except OSError as error:
            raise ClassifierError(f"the command could not be started ({error})") from None
        except subprocess.TimeoutExpired:
            raise ClassifierError(
                f"the command did not answer within {TIMEOUT_SECONDS:g} seconds"
            ) from None
        if completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", "replace").strip().splitlines()
            raise ClassifierError(
                f"the command failed with exit code {completed.returncode}"
                + (f": {detail[-1]}" if detail else "")
            )
        return parse_answer(completed.stdout.decode("utf-8", "replace"))
