"""Plain variables that cross between languages, with no `shared[...]`.

A top-level name that two languages both mention is one variable for the whole
file. When one language changes it, the other sees the new value the next time
it runs a block or makes or answers a call. The rules:

* Only names that two or more languages mention can ever cross. A name that
  only Python uses (a database connection, a big list) is never copied.
* The last write wins. A language that needs a name gets the newest value just
  before its block runs, and reports changed values just after.
* Changing a list or dictionary and replacing it are told apart: a change
  updates the object the other language already has, so its other names for it
  see the change; a replacement gives it a new object. Names that are one
  object stay one object.
* A value that cannot cross (a function, a module, a connection, a set) fails
  at the line of the block that needs it, and the message says why. It is never
  dropped silently.
* Names a language already has (`print`, `URL`, `console`) are never replaced.

The names come from each language's own parser (`Analysis.reads`, `writes` and
`deferred_reads`), so building the table runs no user code. Values travel as
JSON, like `shared`, so they follow the rules in shared.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, NamedTuple

from omnic.adapters import Registry
from omnic.adapters.base import BlockError, BlockResult
from omnic.plan import Block, Plan

# Names that mean something to Omnic or to the runtimes' module systems.
RESERVED = frozenset({
    "shared", "live", "require", "module", "exports", "globalThis", "global",
})
_IDENTIFIER = re.compile(r"^[A-Za-z_$][\w$]*$")
# Problems that mean "there is no value any more". They only stop a block that
# itself uses the name, because another block may be about to set it again.
_NO_VALUE = ("deleted", "undefined")


class Prepared(NamedTuple):
    """What to hand a block before it runs (see BlockRequest)."""

    imports: dict[str, Any]
    exports: tuple[str, ...]
    in_place: tuple[str, ...]
    same: tuple[tuple[str, ...], ...]
    versions: dict[str, int]
    replaced: dict[str, int]


@dataclass
class _Entry:
    """The newest value of one variable, and who set it."""

    value: Any
    version: int
    owner: str  # language that set it last
    line: int  # first line of the block that set it
    problem: dict[str, str] | None = None  # set when the value cannot cross
    replaced: int = 0  # newest version that was a new object, not a change to the old one


def _facts(plan: Plan, block: Block) -> tuple[set[str], set[str], set[str]]:
    """(needed, written, used later) top-level names of one block."""
    needed: set[str] = set()
    written: set[str] = set()
    deferred: set[str] = set()
    for index in block.statements:
        analysis = plan.statements[index].analyses.get(block.language)
        if analysis is None:
            continue
        needed |= analysis.reads - written  # created earlier in this block: not needed from outside
        deferred |= analysis.deferred_reads
        written |= analysis.writes
    return needed, written, deferred


class Names:
    """Carries plain variables between blocks of different languages."""

    def __init__(self, plan: Plan, registry: Registry) -> None:
        self._registry = registry
        languages = [adapter for adapter in registry if adapter.shares_names]
        self._languages = {adapter.name for adapter in languages}
        reserved = set(RESERVED)
        for adapter in registry:
            reserved.update(adapter.all_names)

        used: dict[str, set[str]] = {name: set() for name in self._languages}
        mentioned: dict[str, set[str]] = {name: set() for name in self._languages}
        for block in plan.blocks:
            if block.language not in self._languages:
                continue
            builtins = registry.get(block.language).builtin_names()
            needed, written, deferred = _facts(plan, block)

            def usable(name: str) -> bool:
                return (_IDENTIFIER.match(name) is not None and not name.startswith("__")
                        and name not in reserved and name not in builtins)

            reads = {name for name in needed | deferred if usable(name)}
            used[block.language] |= reads
            mentioned[block.language] |= reads | {name for name in written if usable(name)}

        # Only a name that two languages mention can cross.
        counts: dict[str, int] = {}
        for language in self._languages:
            for name in mentioned[language]:
                counts[name] = counts.get(name, 0) + 1
        cross = {name for name, count in counts.items() if count >= 2}
        self._need = {language: used[language] & cross for language in self._languages}
        self._export = {language: tuple(sorted(mentioned[language] & cross)) for language in self._languages}

        # Worked out once: these are asked for before every block.
        self._deliver = {language: tuple(sorted(self._need[language].union(self._export[language])))
                         for language in self._languages}
        self._used_by: dict[int, set[str]] = {}  # block start line -> names the block uses
        self._written_by: dict[int, set[str]] = {}
        for block in plan.blocks:
            needed, written, deferred = _facts(plan, block)
            self._used_by[block.start_line] = needed | deferred
            self._written_by[block.start_line] = written

        self._table: dict[str, _Entry] = {}
        self._held: dict[str, dict[str, int]] = {language: {} for language in self._languages}
        self._own_unshared: dict[str, set[str]] = {language: set() for language in self._languages}
        self._same: dict[str, tuple[tuple[str, ...], ...]] = {}  # language -> names that are one object

    @property
    def crossing(self) -> frozenset[str]:
        """Names that may cross in this program."""
        return frozenset(name for names in self._export.values() for name in names)

    # ----- before a block -------------------------------------------------------

    def prepare(self, block: Block) -> Prepared | BlockError:
        """What to hand a block before it runs: variables to set, names to report."""
        language = block.language
        if language not in self._languages:
            return Prepared({}, (), (), (), {}, {})
        held = self._held[language]
        imports: dict[str, Any] = {}
        in_place: list[str] = []
        for name in self._deliver[language]:
            entry = self._table.get(name)
            if entry is None or entry.owner == language or held.get(name) == entry.version:
                continue
            changed = name in held and held[name] >= entry.replaced  # changed, not replaced
            # A language that never reads the name again may still reach the
            # object through another name, so changes to it are delivered too.
            # Refresh a write-only name already in this worker too. Otherwise
            # assigning its old local value looks like no change at all.
            rewrites = (name in held and name in self._written_by[block.start_line]
                        and entry.problem is None)
            if name not in self._need[language] and not changed and not rewrites:
                continue
            if entry.problem is not None:
                if name in self._own_unshared[language]:
                    continue  # this language has its own value of that kind
                if entry.problem.get("type") in _NO_VALUE and name not in self._used_by[block.start_line]:
                    continue
                return self._cannot_cross(block, name, entry)
            imports[name] = entry.value
            if changed:
                in_place.append(name)
            held[name] = entry.version
            self._own_unshared[language].discard(name)
        return Prepared(imports, self._export[language], tuple(in_place),
                        self._groups(language, imports),
                        # Even a write-only block must supersede the last write.
                        {name: entry.version for name, entry in self._table.items()},
                        {name: self._table[name].replaced for name in imports})

    def _groups(self, language: str, imports: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
        """Names `language` must make one object, because they are one elsewhere."""
        held = self._held[language]
        groups: list[tuple[str, ...]] = []
        for owner, owned in self._same.items():
            if owner == language:
                continue
            for group in owned:
                current = tuple(
                    name for name in group
                    if name in self._need[language] and name in self._table
                    and self._table[name].owner == owner
                    and held.get(name) == self._table[name].version
                )
                if len(current) > 1 and any(name in imports for name in current):
                    groups.append(current)
        return tuple(groups)

    def _cannot_cross(self, block: Block, name: str, entry: _Entry) -> BlockError:
        owner = self._registry.get(entry.owner)
        reader = self._registry.get(block.language)
        problem = entry.problem or {}
        if problem.get("type") in _NO_VALUE:
            what = ("deleted it" if problem["type"] == "deleted"
                    else 'set it to undefined (use null for "no value")')
            message = (
                f"{reader.display_name} needs `{name}`, but {owner.display_name} {what} "
                f"in the block at line {entry.line}."
            )
        elif problem.get("type") == "function":
            call = f"{entry.owner}.{name}(...)"
            if block.language == "javascript":
                call = f"await {call}"
            message = (
                f"`{name}` is a function defined in {owner.display_name} (line {entry.line}), "
                f"and functions cannot be copied to {reader.display_name}. "
                f"Call it as `{call}` instead, or write the code that needs it in {owner.display_name}."
            )
        else:
            message = (
                f"{reader.display_name} needs `{name}`, which {owner.display_name} set at "
                f"line {entry.line}, but {problem.get('message', 'it cannot be shared.')}"
            )
        return BlockError("shared", message, line=_line_of(block, name))

    # ----- after a block --------------------------------------------------------

    def accept(self, block: Block, result: BlockResult) -> None:
        """Take the variables a block changed."""
        self.accept_changes(block.language, block.start_line, result)

    def accept_changes(self, language: str, line: int, result: BlockResult) -> None:
        """A block result or a background call. Older reports can arrive late."""
        if language not in self._languages:
            return
        held = self._held[language]
        for name in result.names.keys() | result.unshared.keys():
            old = self._table.get(name)
            version = result.versions.get(name, (old.version if old else 0) + 1)
            held[name] = max(held.get(name, 0), version)
            if old and version <= old.version:
                continue
            problem = result.unshared.get(name)
            replaced = old.replaced if old and name in result.in_place else version
            self._table[name] = _Entry(result.names.get(name), version, language, line,
                                       problem, result.replaced.get(name, replaced))
            if problem:
                self._own_unshared[language].add(name)
            else:
                self._own_unshared[language].discard(name)
        for name in result.both:
            for peer in self._held.values():
                peer[name] = max(peer.get(name, 0), result.versions[name])
        # Do not undo a newer alias assignment with a late snapshot.
        if all(version >= held.get(name, 0) for name, version in result.versions.items()):
            self._same[language] = result.same


def _line_of(block: Block, name: str) -> int:
    """The file line of the first mention of `name` in a block."""
    pattern = re.compile(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])")
    for offset, text in enumerate(block.code.split("\n")):
        if pattern.search(text):
            return block.start_line + offset
    return block.start_line
