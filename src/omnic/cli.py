"""The `omnic` command.

    omnic run FILE        run a .poly program
    omnic inspect FILE    show how the file would be split and run; runs nothing
    omnic doctor          check that the needed runtimes are installed
    omnic verify A B      compare functions in two files on the same inputs (docs/VERIFY.md)

`--json` and `--events` print the machine-readable forms described in
docs/CLI_INTERFACE.md. Exit codes are listed in omnic/errors.py.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
from pathlib import Path

from omnic import __version__, verify_cli
from omnic.adapters import Registry, default_registry
from omnic.classifier import Classifier, CommandClassifier
from omnic.defaults import DEFAULT_TIMEOUT_SECONDS
from omnic.errors import (
    EXIT_ENVIRONMENT,
    EXIT_INTERNAL,
    EXIT_INTERRUPTED,
    EXIT_NOT_RUNNABLE,
    EXIT_OK,
    EXIT_USAGE,
    OmnicError,
    UsageError,
)

TRUST_NOTE = (
    "Omnic runs your program with your own permissions. It is not a security "
    "sandbox: only run .poly files you trust."
)


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(
            "the time limit must be a number of seconds, or 0 for no limit")
    return value


def _add_detection_options(parser: argparse.ArgumentParser) -> None:
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--strict", action="store_true",
        help="stop when a statement's language is uncertain (this is the default)",
    )
    mode.add_argument(
        "--permissive", action="store_true",
        help="experimental: guess uncertain languages and warn instead of stopping",
    )
    parser.add_argument(
        "--classifier-command", metavar="COMMAND",
        help="optional program asked about statements local rules cannot decide; "
        "it receives the statement and nearby statements (see docs/PRIVACY.md)",
    )
    parser.add_argument(
        "--offline", action="store_true",
        help="never use a classifier, even if --classifier-command is given",
    )
    parser.add_argument(
        "--no-predict", action="store_true",
        help="do not predict languages from nearby code; ask about every open statement instead",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnic",
        description="Run one program made of blocks in several languages. " + TRUST_NOTE,
    )
    parser.add_argument("--version", action="version", version=f"omnic {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    run = commands.add_parser("run", help="run a .poly program", description=TRUST_NOTE)
    run.add_argument("file", help="the .poly file to run")
    _add_detection_options(run)
    run.add_argument(
        "--timeout", type=_seconds, default=DEFAULT_TIMEOUT_SECONDS, metavar="SECONDS",
        help=f"time limit for each block (default {DEFAULT_TIMEOUT_SECONDS:g}); 0 means no limit, "
        "for blocks that keep running such as a server",
    )
    run.add_argument("--no-labels", action="store_true",
                     help="print program output without the [language] prefix")
    run.add_argument("--events", action="store_true",
                     help="print progress as JSON lines for editors and scripts")
    run.add_argument("--control-stdin", action="store_true",
                     help="stop the run when standard input closes or sends `stop` (for editors)")

    inspect = commands.add_parser(
        "inspect", help="show blocks and language choices without running anything",
        description="Shows statement boundaries, candidate languages, the chosen language, "
        "and the reasons. Syntax checkers read the text; no user code is executed.",
    )
    inspect.add_argument("file", help="the .poly file to inspect")
    _add_detection_options(inspect)
    inspect.add_argument("--json", action="store_true", help="print the omnic.inspect JSON report")
    inspect.add_argument("--stdin", action="store_true",
                         help="read the program text from standard input; FILE is used as its name")

    doctor = commands.add_parser("doctor", help="check that the needed runtimes are installed")
    doctor.add_argument("--json", action="store_true", help="print the omnic.doctor JSON report")
    verify_cli.add_parser(commands)
    return parser


def _read_program(args: argparse.Namespace) -> str:
    if getattr(args, "stdin", False):
        data = sys.stdin.buffer.read()
        name = "standard input"
    else:
        path = Path(args.file)
        if path.is_dir():
            raise UsageError(f"{args.file} is a folder, not a .poly file.")
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise UsageError(f"The file {args.file} does not exist.") from None
        except OSError as error:
            raise UsageError(f"The file {args.file} could not be read: {error}") from None
        name = args.file
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UsageError(f"{name} is not UTF-8 text. Save the file as UTF-8.") from None


def _classifier(args: argparse.Namespace) -> Classifier | None:
    # The only switch that enables a classifier is the explicit option, and
    # --offline always wins. No environment variable is consulted.
    if args.offline or not args.classifier_command:
        return None
    return CommandClassifier(args.classifier_command)


def _watch_stdin(cancel: threading.Event) -> None:
    def watch() -> None:
        # Read the raw file descriptor, not sys.stdin: a thread still waiting
        # inside sys.stdin when the program ends would crash Python on exit.
        pending = b""
        try:
            descriptor = sys.stdin.fileno()
            while b"stop" not in pending.lower():
                chunk = os.read(descriptor, 1024)
                if not chunk:
                    break
                pending = (pending + chunk)[-64:]
        except (OSError, ValueError):
            pass
        cancel.set()

    threading.Thread(target=watch, daemon=True).start()


def _command_run(args: argparse.Namespace, registry: Registry) -> int:
    from omnic.engine import execute
    from omnic.output import EventSink, TextSink
    from omnic.plan import build_plan

    text = _read_program(args)
    plan = build_plan(text, args.file, registry, permissive=args.permissive,
                      classifier=_classifier(args), predict=not args.no_predict)
    sink = EventSink() if args.events else TextSink(registry, labels=not args.no_labels)
    cancel = threading.Event()
    if args.control_stdin:
        _watch_stdin(cancel)
    return execute(plan, registry, sink, timeout=args.timeout, cancel=cancel)


def _command_inspect(args: argparse.Namespace, registry: Registry) -> int:
    from omnic.plan import build_plan
    from omnic.report import plan_json, plan_text

    text = _read_program(args)
    plan = build_plan(text, args.file, registry, permissive=args.permissive,
                      classifier=_classifier(args), predict=not args.no_predict)
    if args.json:
        print(json.dumps(plan_json(plan, registry), ensure_ascii=True, indent=2))
    else:
        print(plan_text(plan, registry))
    if plan.runnable:
        return EXIT_OK
    return EXIT_ENVIRONMENT if plan.missing_runtime else EXIT_NOT_RUNNABLE


def _command_doctor(args: argparse.Namespace, registry: Registry) -> int:
    from omnic.report import doctor_json, doctor_text

    report = doctor_json(registry)
    print(json.dumps(report, ensure_ascii=True, indent=2) if args.json else doctor_text(report))
    return EXIT_OK if report["ok"] else EXIT_ENVIRONMENT


def main(argv: list[str] | None = None, registry: Registry | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Program output may contain any character; never crash on printing it.
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_USAGE
    if args.command == "verify":
        # The comparison operation starts its own observers; no .poly registry needed.
        try:
            return verify_cli.command(args)
        except UsageError as error:
            print(f"omnic: {error}", file=sys.stderr)
            return EXIT_USAGE
        except OmnicError as error:
            print(f"omnic: {error}", file=sys.stderr)
            return EXIT_INTERNAL
        except KeyboardInterrupt:
            print("omnic: interrupted.", file=sys.stderr)
            return EXIT_INTERRUPTED
    owns_registry = registry is None
    registry = registry or default_registry()
    handlers = {"run": _command_run, "inspect": _command_inspect, "doctor": _command_doctor}
    try:
        return handlers[args.command](args, registry)
    except UsageError as error:
        print(f"omnic: {error}", file=sys.stderr)
        return EXIT_USAGE
    except OmnicError as error:
        print(f"omnic: {error}", file=sys.stderr)
        return EXIT_INTERNAL
    except KeyboardInterrupt:
        print("omnic: interrupted.", file=sys.stderr)
        return EXIT_INTERRUPTED
    finally:
        if owns_registry:
            registry.close()


if __name__ == "__main__":
    sys.exit(main())
