"""Python language adapter.

Syntax checks and name analysis use Python's own parser (`ast`), which reads
code without running it. Blocks run in a separate, long-lived Python process
(workers/python_worker.py).
"""

from __future__ import annotations

import ast
import builtins
import codeop
import json
import math
import os
import subprocess
import sys
import warnings
from pathlib import Path

from omnic.adapters.base import (
    Analysis,
    Evidence,
    LanguageAdapter,
    RuntimeStatus,
    SyntaxCheck,
    Worker,
    WorkerContext,
)
from omnic.procworker import ProcessWorker

MINIMUM_VERSION = (3, 10)
WORKER_PATH = Path(__file__).parent / "workers" / "python_worker.py"

# Names whose use means the code can create variables Omnic cannot see.
_DYNAMIC_NAMES = {"exec", "eval", "globals", "locals", "vars", "__import__", "__builtins__"}

# Methods that Python's built-in text, list, and dictionary types have and
# JavaScript's do not. Calling one is strong evidence of Python.
_PYTHON_METHODS = {
    "append": "lists", "extend": "lists", "insert": "lists",
    "items": "dictionaries", "setdefault": "dictionaries", "update": "dictionaries",
    "upper": "text", "lower": "text", "strip": "text", "lstrip": "text", "rstrip": "text",
    "startswith": "text", "endswith": "text", "format": "text", "title": "text",
    "capitalize": "text", "isdigit": "text", "splitlines": "text", "encode": "text",
}
_DICT_METHODS = {
    "get", "items", "keys", "values", "update", "pop", "setdefault", "clear", "copy", "popitem",
}


class _Facts(ast.NodeVisitor):
    """Collect names a piece of Python reads and creates at the top level.

    Function bodies are skipped: they run later, when the function is called,
    so the names they use do not have to exist yet.
    """

    def __init__(self) -> None:
        self.reads: set[str] = set()
        self.writes: set[str] = set()
        self.local: set[str] = set()  # bound by def, class or import: cannot cross
        self.deferred: set[str] = set()
        self.dynamic = False
        self.evidence: list[Evidence] = []
        self.notes: list[str] = []
        self._local_scopes: list[set[str]] = []

    # -- names --
    #
    # Nodes are visited in the order Python evaluates them, so `self.writes`
    # always holds the names created so far. A name counts as "read" only if
    # it is used before this text creates it: `x = x + 1` reads x, while
    # `x = 1; y = x` does not.

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            if any(node.id in scope for scope in self._local_scopes):
                return
            if node.id in _DYNAMIC_NAMES:
                self.dynamic = True
            if node.id not in self.writes:
                self.reads.add(node.id)
        elif not self._local_scopes:
            self.writes.add(node.id)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self.visit(target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)
            self.visit(node.target)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        # `total += 5` needs `total` to exist already.
        if isinstance(node.target, ast.Name):
            if node.target.id not in self.writes and not self._local_scopes:
                self.reads.add(node.target.id)
            self.visit(node.value)
            self.writes.add(node.target.id)
        else:
            self.visit(node.value)
            self.visit(node.target)

    def _loop(self, node: ast.For | ast.AsyncFor) -> None:
        self.visit(node.iter)
        self.visit(node.target)
        for statement in [*node.body, *node.orelse]:
            self.visit(statement)

    visit_For = _loop
    visit_AsyncFor = _loop

    def _defer(self, nodes: list[ast.AST], args: ast.arguments | None = None) -> None:
        """Remember global reads in code that runs later, excluding parameters."""
        parameters = set()
        if args is not None:
            parameters = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs,
                                              args.vararg, args.kwarg) if arg is not None}
        reads = set()
        for node in nodes:
            for inner in ast.walk(node):
                if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Load):
                    reads.add(inner.id)
                elif isinstance(inner, ast.Global):
                    # A nested function can explicitly bypass an outer parameter.
                    parameters.difference_update(inner.names)
        self.deferred.update(reads - parameters)

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.visit(default)
        self.writes.add(node.name)
        self.local.add(node.name)
        self._defer(node.body, node.args)
        # `global x` inside a function lets it create a top-level name later.
        for inner in ast.walk(node):
            if isinstance(inner, ast.Global):
                self.writes.update(inner.names)

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.visit(default)
        self._defer([node.body], node.args)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for part in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(part)
        self.writes.add(node.name)
        self.local.add(node.name)
        self._defer(node.body)

    def _comprehension(self, node: ast.AST) -> None:
        bound = {
            name.id
            for generator in node.generators  # type: ignore[attr-defined]
            for name in ast.walk(generator.target)
            if isinstance(name, ast.Name)
        }
        self._local_scopes.append(bound)
        self.generic_visit(node)
        self._local_scopes.pop()

    visit_ListComp = _comprehension
    visit_SetComp = _comprehension
    visit_DictComp = _comprehension
    visit_GeneratorExp = _comprehension

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        # `(x := value)` creates x in the surrounding scope, even inside a
        # comprehension.
        self.visit(node.value)
        self.writes.add(node.target.id)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.writes.add(alias.asname or alias.name.split(".")[0])
            self.local.add(alias.asname or alias.name.split(".")[0])
            if alias.name == "builtins":
                self.dynamic = True

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                self.dynamic = True
            else:
                self.writes.add(alias.asname or alias.name)
                self.local.add(alias.asname or alias.name)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.writes.add(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name:
            self.writes.add(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name:
            self.writes.add(node.name)

    # -- evidence and notes --

    def visit_Call(self, node: ast.Call) -> None:
        function = node.func
        if isinstance(function, ast.Attribute):
            receiver_is_shared = isinstance(function.value, ast.Name) and function.value.id == "shared"
            if receiver_is_shared and function.attr in _DICT_METHODS:
                self.evidence.append(Evidence(
                    "strong",
                    f"`shared.{function.attr}(...)` is a Python dictionary method",
                ))
            elif function.attr in _PYTHON_METHODS:
                self.evidence.append(Evidence(
                    "strong",
                    f"`.{function.attr}(...)` is a method of Python {_PYTHON_METHODS[function.attr]}",
                ))
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, ast.FloorDiv):
            self.notes.append("`//` is floor division (7 // 2 is 3)")
            right = node.right
            if isinstance(right, ast.Constant) and type(right.value) in (int, float):
                self.evidence.append(Evidence(
                    "likely",
                    f"`// {right.value}` divides by a number; as a JavaScript comment it would "
                    f"hold only `{right.value}`, which is unusual",
                ))
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
            self.notes.append("`==` and `!=` never convert types (1 == \"1\" is False)")
        self.generic_visit(node)


MAX_SAFE_INTEGER = 2**53 - 1
MAX_EFFECT_DEPTH = 64


def _plain_text(code: str, node: ast.AST) -> str | None:
    """The value of a plain one-line text literal such as "abc", else None.

    Escapes, prefixes (f, r, b), triple quotes, and joined literals are left
    out because Python and JavaScript read some of them differently.
    """
    if not (isinstance(node, ast.Constant) and type(node.value) is str):
        return None
    segment = ast.get_source_segment(code, node)
    if not segment or segment[0] not in "\"'":
        return None
    if segment != segment[0] + node.value + segment[0] or "\\" in node.value:
        return None
    return node.value


def _shared_key(code: str, node: ast.AST) -> str | None:
    """`shared["key"]` -> "key"."""
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "shared"
    ):
        return _plain_text(code, node.slice)
    return None


def _portable_number(node: ast.AST, negative: bool) -> dict | None:
    if not isinstance(node, ast.Constant):
        return None
    value = node.value
    if type(value) is int:
        value = -value if negative else value
        return {"int": value} if abs(value) <= MAX_SAFE_INTEGER else None
    if type(value) is float:
        value = -value if negative else value
        # A whole-valued float (2.0, 1e3) stays a float in Python but becomes
        # a whole number in JavaScript, so it does not count as portable.
        if math.isfinite(value) and not value.is_integer():
            return {"float": value}
    return None


def _portable_key(text: str) -> bool:
    """False for keys a JavaScript record treats differently from a dictionary.

    `__proto__` is special there, and keys made of digits are listed first.
    """
    return text != "__proto__" and not text.isdigit()


def _portable_value(code: str, node: ast.AST, depth: int) -> dict | None:
    if depth > MAX_EFFECT_DEPTH:
        return None
    if isinstance(node, ast.Constant):
        if type(node.value) is str:
            text = _plain_text(code, node)
            return None if text is None else {"str": text}
        return _portable_number(node, False)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return _portable_number(node.operand, True)
    if isinstance(node, ast.List):
        items = [_portable_value(code, item, depth + 1) for item in node.elts]
        return None if any(item is None for item in items) else {"list": items}
    if isinstance(node, ast.Dict):
        pairs = []
        for key, item in zip(node.keys, node.values):
            key_text = None if key is None else _plain_text(code, key)
            value = _portable_value(code, item, depth + 1)
            if key_text is None or not _portable_key(key_text) or value is None:
                return None
            pairs.append([key_text, value])
        return {"dict": pairs}
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        key = _shared_key(code, node)
        return None if key is None else {"read": key}
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id != "shared":
        return {"var": node.id}
    return None


def _portable_target(code: str, node: ast.AST) -> dict | None:
    """`shared["key"]` or a plain variable name, as the object of a method call."""
    key = _shared_key(code, node)
    if key is not None:
        return {"read": key}
    if isinstance(node, ast.Name) and node.id != "shared":
        return {"var": node.id}
    return None


def _effect(code: str, tree: ast.Module) -> str | None:
    """Describe the statement in the portable form, or return None.

    Covered: `shared["key"] = VALUE`, `name = VALUE`, `name["key"] = VALUE`,
    and `X.reverse()` where X is a shared entry or a variable. VALUE is built
    from plain values, shared entries, and variables.
    """
    if len(tree.body) != 1:
        return None
    statement = tree.body[0]
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        value = _portable_value(code, statement.value, 0)
        if value is None:
            return None
        target = statement.targets[0]
        key = _shared_key(code, target)
        if key is not None:
            return json.dumps({"set": key, "to": value})
        if isinstance(target, ast.Name) and target.id != "shared":
            return json.dumps({"assign": target.id, "to": value})
        if (
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Name)
            and target.value.id != "shared"
        ):
            entry = _plain_text(code, target.slice)
            if entry is not None and _portable_key(entry):
                return json.dumps({"store": target.value.id, "key": entry, "to": value})
        return None
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        call = statement.value
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "reverse"
            and not call.args
            and not call.keywords
        ):
            on = _portable_target(code, call.func.value)
            if on is not None:
                return json.dumps({"call": "reverse", "on": on})
    return None


def _attribute_store(code: str, tree: ast.Module) -> str | None:
    """NAME, if the code is `NAME.attr = VALUE` or `NAME.attr += VALUE` with a plain VALUE.

    Python cannot do this to a dictionary: it raises an error every time.
    """
    if len(tree.body) != 1:
        return None
    statement = tree.body[0]
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
    elif isinstance(statement, ast.AugAssign):
        target = statement.target
    else:
        return None
    if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)):
        return None
    name = target.value.id
    if name == "shared" or target.attr.startswith("__"):
        return None
    return None if _portable_value(code, statement.value, 0) is None else name


def _is_text(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is str


def _is_number(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) in (int, float)


def _certain_failures(tree: ast.Module) -> tuple[str, ...]:
    """Ways this code always fails in Python, whatever the data.

    Only one simple statement is considered, and only parts that always run:
    code inside functions, lambdas, conditional expressions, `and`/`or`, and
    comprehensions may never run, so it is skipped.
    """
    if len(tree.body) != 1:
        return ()
    statement = tree.body[0]
    if not isinstance(statement, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr)):
        return ()
    found: list[str] = []
    pending: list[ast.AST] = [statement]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Lambda, ast.IfExp, ast.BoolOp, ast.ListComp, ast.SetComp,
                             ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            if (_is_text(node.left) and _is_number(node.right)) or (_is_number(node.left) and _is_text(node.right)):
                word = "adding" if isinstance(node.op, ast.Add) else "subtracting"
                found.append(f"{word} text and a number always raises TypeError in Python")
        pending.extend(ast.iter_child_nodes(node))
    return tuple(dict.fromkeys(found))


def _is_incomplete(code: str) -> bool:
    """True when `code` is the start of valid Python that more lines could finish."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return codeop.compile_command(code, "<omnic>", "exec") is None
    except (SyntaxError, ValueError, OverflowError, RecursionError, MemoryError):
        return False


class PythonAdapter(LanguageAdapter):
    name = "python"
    aliases = ("py",)
    display_name = "Python"
    tag_marker = "#"
    requirements = (
        "Python 3.10 or newer. By default blocks run in the same Python that runs Omnic; "
        "set OMNIC_PYTHON to the path of another python.exe to use its packages."
    )
    persistent_state = True
    needs_build = False
    callable = True
    shares_names = True

    def __init__(self) -> None:
        self._runtime: RuntimeStatus | None = None
        self._builtins = frozenset(dir(builtins)) | {"__name__", "__file__", "__builtins__"}

    def find_runtime(self) -> RuntimeStatus:
        if self._runtime is None:
            self._runtime = self._find_runtime()
        return self._runtime

    def _find_runtime(self) -> RuntimeStatus:
        override = os.environ.get("OMNIC_PYTHON", "").strip()
        if not override:
            version = ".".join(str(part) for part in sys.version_info[:3])
            return RuntimeStatus(True, executable=sys.executable, version=version)
        try:
            completed = subprocess.run(
                [override, "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"],
                capture_output=True, text=True, timeout=15,
            )
            parts = tuple(int(part) for part in completed.stdout.strip().split("."))
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return RuntimeStatus(
                False, executable=override,
                problem=f"OMNIC_PYTHON points to {override!r}, which could not be run as Python.",
                hint="Set OMNIC_PYTHON to the full path of a python.exe, or remove the variable.",
            )
        version = ".".join(str(part) for part in parts)
        if parts[:2] < MINIMUM_VERSION:
            return RuntimeStatus(
                False, executable=override, version=version,
                problem=f"OMNIC_PYTHON points to Python {version}; Omnic needs 3.10 or newer.",
                hint="Point OMNIC_PYTHON at a newer Python, or remove the variable.",
            )
        return RuntimeStatus(True, executable=override, version=version)

    def builtin_names(self) -> frozenset[str]:
        return self._builtins

    def analyze(self, code: str) -> Analysis:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(code)
        except SyntaxError as error:
            column = error.offset if error.offset and error.offset > 0 else None
            return Analysis(SyntaxCheck(
                ok=False,
                incomplete=_is_incomplete(code),
                message=error.msg or "invalid syntax",
                line=error.lineno or 1,
                column=column,
            ))
        except (ValueError, RecursionError, MemoryError) as error:
            return Analysis(SyntaxCheck(ok=False, message=str(error) or type(error).__name__, line=1))
        facts = _Facts()
        try:
            facts.visit(tree)
        except RecursionError:
            # Extremely deep code: it is valid, we just learn nothing more.
            return Analysis(SyntaxCheck(ok=True), dynamic_scope=True)
        for name in sorted(facts.writes):
            if "_" in name.strip("_") and name.lower() == name:
                facts.evidence.append(Evidence("hint", f"`{name}` uses snake_case, the usual Python style"))
                break
        return Analysis(
            syntax=SyntaxCheck(ok=True),
            reads=frozenset(facts.reads),
            writes=frozenset(facts.writes),
            local_writes=frozenset(facts.local),
            deferred_reads=frozenset(facts.deferred),
            dynamic_scope=facts.dynamic,
            evidence=tuple(dict.fromkeys(facts.evidence)),
            empty=not tree.body,
            effect=_effect(code, tree),
            failures=_certain_failures(tree),
            fails_on_dict=_attribute_store(code, tree),
            notes=tuple(dict.fromkeys(facts.notes)),
        )

    def start_worker(self, context: WorkerContext) -> Worker:
        runtime = self.find_runtime()
        assert runtime.executable is not None
        env = dict(os.environ, OMNIC_PEERS=",".join(p for p in context.peers if p != self.name))
        if context.links is not None:
            env["OMNIC_LINK_ADDRESS"] = context.links.address(self.name)
            env["OMNIC_LINK_SECRET"] = context.links.secret
        return ProcessWorker(
            [runtime.executable, str(WORKER_PATH)], language=self.display_name, context=context,
            env=env, reads_while_writing=True,  # its input has a thread of its own
            name=self.name, link_role="listen", private_input=True,
        )
