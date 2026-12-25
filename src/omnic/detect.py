"""Choose a language for each statement, in layers.

1. Explicit: a header or an inline tag. Never overridden.
2. Syntax: only one installed language accepts the text.
3. Local evidence that the statement cannot work in the other candidates:
   * names: it reads a name that exists in only one runtime (a built-in such
     as `print` or `console`, or a variable an earlier statement defined);
   * patterns: it uses a method or access form only one language has.
4. Same effect: a statement that does exactly the same thing in every
   candidate language (such as `shared["limit"] = 10`) needs no choice. It
   joins the neighbouring code. Adapters describe effects only for a small,
   checked form, so this never applies to code whose meaning could differ.
5. Optional classifier, only when the user enabled one and not offline.
6. Prediction (on unless --no-predict): for a statement that is still open,
   the language of the code just before and after it, plus clues inside it
   (such as `// 2` reading as division). It decides only when those agree
   clearly, and every prediction is reported as a note. A tag always wins.

Whatever is still open after that is *unresolved*. Strict mode reports it and
nothing runs. Permissive mode guesses and warns.

Local evidence is a set of rules, not a measurement. It is reported as reasons
and as the labels "strong" or "hint", never as a probability.
"""

from __future__ import annotations

import json

from omnic.adapters import Registry
from omnic.classifier import Classifier, ClassifyRequest
from omnic.errors import ClassifierError
from omnic.segment import Statement

SHARED_NAME = "shared"
CLASSIFIER_MIN_CONFIDENCE = 0.8
CLASSIFIER_MAX_REQUESTS = 20
CONTEXT_STATEMENTS = 3


def _lines(statement: Statement) -> str:
    if statement.start_line == statement.end_line:
        return f"line {statement.start_line}"
    return f"lines {statement.start_line}-{statement.end_line}"


class Detector:
    def __init__(self, statements: list[Statement], registry: Registry) -> None:
        self.statements = statements
        self.registry = registry
        self._builtins: dict[str, frozenset[str]] | None = None
        # Languages whose plain variables cross to each other (see names.py).
        self._sharing = frozenset(adapter.name for adapter in registry if adapter.shares_names)

    def _from_another_language(self, index: int, language: str, name: str) -> bool:
        """Could another language have defined `name` for `language` to use?

        Python and JavaScript carry plain variables to each other, so a name
        that only the other language defines is no proof that the statement
        belongs to the other language. (A built-in such as `print` still is.)
        """
        if language not in self._sharing:
            return False
        for earlier in self.statements[:index]:
            for other in earlier.candidates:
                if other == language or other not in self._sharing:
                    continue
                analysis = earlier.analyses.get(other)
                if (analysis is not None and name in analysis.writes
                        and name not in analysis.local_writes):
                    return True
        return False

    @property
    def builtins(self) -> dict[str, frozenset[str]]:
        # Asked for only when some statement has several candidates, which
        # can only happen when every runtime is installed.
        if self._builtins is None:
            callable_names = {adapter.name for adapter in self.registry if adapter.callable}
            self._builtins = {
                # A language that can make calls has the other callable
                # languages as names: `python` exists in JavaScript, and
                # `javascript` in Python.
                # `live` (handles) exists in all of them.
                adapter.name: adapter.builtin_names() | (
                    frozenset(callable_names - {adapter.name}) | {"live"} if adapter.callable else frozenset()
                )
                for adapter in self.registry
            }
        return self._builtins

    def display(self, language: str) -> str:
        return self.registry.get(language).display_name

    def _decide(self, statement: Statement, language: str, method: str) -> None:
        statement.candidates = [language]
        statement.language = language
        statement.method = method
        statement.status = "resolved"

    # ----- layers 1 and 2 ---------------------------------------------------------

    def explicit_and_syntax(self) -> None:
        for statement in self.statements:
            if statement.status == "error" or statement.method == "header":
                continue
            if statement.tag is not None:
                self._decide(statement, statement.tag.language, "tag")
                statement.reasons.append(
                    f"tagged `{statement.tag.marker} {statement.tag.alias}` "
                    f"on line {statement.tag_line}"
                )
                continue
            if len(statement.candidates) == 1:
                language = statement.candidates[0]
                self._decide(statement, language, "syntax")
                others = [
                    f"{self.display(other)} reports: {analysis.syntax.message}"
                    for other, analysis in statement.analyses.items()
                    if other != language and analysis.syntax.relevant
                ]
                statement.reasons.append(
                    f"only valid as {self.display(language)}" + ("; " + "; ".join(others) if others else "")
                )

    # ----- layer 3: names -----------------------------------------------------------

    def _exists(self, index: int, language: str, name: str) -> bool:
        """Could `name` exist in `language` when statement `index` runs?"""
        if name == SHARED_NAME or name in self.builtins[language]:
            return True
        for earlier in self.statements[:index]:
            if language not in earlier.candidates:
                continue
            analysis = earlier.analyses.get(language)
            if analysis is None or analysis.dynamic_scope or name in analysis.writes:
                return True
        return self._from_another_language(index, language, name)

    def _visibly_exists(self, index: int, language: str, name: str) -> bool:
        """Like `_exists`, but ignores names that code might create invisibly."""
        if name == SHARED_NAME or name in self.builtins[language]:
            return True
        for earlier in self.statements[:index]:
            analysis = earlier.analyses.get(language)
            if language in earlier.candidates and analysis is not None and name in analysis.writes:
                return True
        return self._from_another_language(index, language, name)

    def _origin(self, index: int, name: str, missing_in: str) -> str:
        """Say where a name does exist, to explain why a language was ruled out."""
        for adapter in self.registry:
            if adapter.name == missing_in:
                continue
            if name in self.builtins[adapter.name]:
                return f"`{name}` is built into {adapter.display_name}"
            for earlier in self.statements[:index]:
                analysis = earlier.analyses.get(adapter.name)
                if (
                    earlier.candidates == [adapter.name]
                    and analysis is not None
                    and name in analysis.writes
                ):
                    return (
                        f"`{name}` is defined by the {adapter.display_name} code "
                        f"on line {earlier.start_line}"
                    )
        return f"`{name}` is not defined"

    def _eliminate_by_names(self) -> bool:
        changed = False
        for index, statement in enumerate(self.statements):
            if len(statement.candidates) < 2 or statement.conflict or statement.status == "error":
                continue
            impossible: dict[str, list[str]] = {}
            for language in statement.candidates:
                missing = sorted(
                    name for name in statement.analyses[language].reads
                    if not self._exists(index, language, name)
                )
                if missing:
                    impossible[language] = missing
            if not impossible:
                continue
            explanations = [
                f"not {self.display(language)}: {self._origin(index, names[0], language)} "
                f"and does not exist in {self.display(language)}"
                for language, names in impossible.items()
            ]
            survivors = [c for c in statement.candidates if c not in impossible]
            if not survivors:
                statement.conflict = True
                statement.reasons.append(
                    "the names it uses point to different languages: " + "; ".join(explanations)
                )
                continue
            statement.reasons.extend(explanations)
            statement.candidates = survivors
            changed = True
            if len(survivors) == 1:
                self._decide(statement, survivors[0], "names")
        return changed

    def _dynamic_before(self, index: int, language: str) -> bool:
        return any(
            language in earlier.candidates
            and (
                earlier.analyses.get(language) is None
                or earlier.analyses[language].dynamic_scope
            )
            for earlier in self.statements[:index]
        )

    def _require_definers(self) -> bool:
        """A decided statement needs its names; the only possible definer must match."""
        changed = False
        for index, user in enumerate(self.statements):
            if len(user.candidates) != 1 or user.status == "error":
                continue
            language = user.candidates[0]
            analysis = user.analyses.get(language)
            if analysis is None or not analysis.syntax.ok or self._dynamic_before(index, language):
                continue
            for name in sorted(analysis.reads):
                if name == SHARED_NAME or name in self.builtins[language]:
                    continue
                if self._from_another_language(index, language, name):
                    continue  # the other language may be the one that defines it
                definers = [
                    earlier for earlier in self.statements[:index]
                    if language in earlier.candidates
                    and earlier.analyses.get(language) is not None
                    and name in earlier.analyses[language].writes
                ]
                if len(definers) != 1:
                    continue
                definer = definers[0]
                if len(definer.candidates) < 2 or definer.conflict:
                    continue
                definer.reasons.append(
                    f"`{name}` is used by the {self.display(language)} code on "
                    f"line {user.start_line}, and this is the only statement that defines it"
                )
                self._decide(definer, language, "names")
                changed = True
        return changed

    # ----- layer 3: patterns --------------------------------------------------------

    def _decide_by_patterns(self) -> bool:
        changed = False
        for statement in self.statements:
            if len(statement.candidates) < 2 or statement.conflict or statement.status == "error":
                continue
            strong = {
                language: [
                    e.reason for e in statement.analyses[language].evidence
                    if e.strength == "strong"
                ]
                for language in statement.candidates
            }
            supported = [language for language in statement.candidates if strong[language]]
            if len(supported) == 1:
                statement.reasons.extend(strong[supported[0]])
                self._decide(statement, supported[0], "pattern")
                changed = True
            elif len(supported) > 1:
                statement.conflict = True
                statement.reasons.append(
                    "its patterns point to different languages: " + "; ".join(
                        f"{self.display(language)}: {strong[language][0]}" for language in supported
                    )
                )
        return changed

    def _dictionaries_before(self, index: int) -> set[str]:
        """Names that certainly hold a plain dictionary when statement `index` runs.

        A name is known from the line that gives it a dictionary. Only lines
        that cannot call anything may follow: plain assignments, shared
        entries, and storing into a dictionary already known. Any other line
        might hand a name a different object, so everything is forgotten.
        """
        builtin = set().union(*(self.builtins[adapter.name] for adapter in self.registry.detectable))
        known: set[str] = set()
        for earlier in self.statements[:index]:
            effect = self._same_effect(earlier) if earlier.candidates else None
            if effect is not None and "assign" in effect:
                if "dict" in effect["to"] and effect["assign"] not in builtin:
                    known.add(effect["assign"])
                else:
                    known.discard(effect["assign"])
            elif effect is not None and "set" in effect:
                continue
            elif effect is not None and "store" in effect:
                if effect["store"] not in known:
                    known.clear()
            elif not any(a.fails_on_dict in known for a in earlier.analyses.values() if a.fails_on_dict):
                known.clear()
        return known

    def _failures(self, index: int, statement: Statement, language: str) -> tuple[str, ...]:
        analysis = statement.analyses[language]
        name = analysis.fails_on_dict
        if name is not None and name in self._dictionaries_before(index):
            return (*analysis.failures, f"`{name}` holds a plain dictionary here, "
                    "and storing into an attribute of a dictionary always fails")
        return analysis.failures

    def _eliminate_failures(self) -> bool:
        """Rule out languages in which a statement would certainly fail."""
        changed = False
        for index, statement in enumerate(self.statements):
            if len(statement.candidates) < 2 or statement.conflict or statement.status == "error":
                continue
            found = {language: self._failures(index, statement, language) for language in statement.candidates}
            failing = {language: reasons for language, reasons in found.items() if reasons}
            if not failing:
                continue
            survivors = [language for language in statement.candidates if language not in failing]
            explanations = [f"not {self.display(language)}: {reasons[0]}" for language, reasons in failing.items()]
            if not survivors:
                statement.conflict = True
                statement.reasons.append("it would fail in every language: " + "; ".join(explanations))
                continue
            statement.reasons.extend(explanations)
            statement.candidates = survivors
            changed = True
            if len(survivors) == 1:
                self._decide(statement, survivors[0], "failure")
        return changed

    def local_evidence(self) -> None:
        self._eliminate_failures()
        while True:
            changed = False
            while self._eliminate_by_names() or self._require_definers():
                changed = True
            if self._decide_by_patterns():
                changed = True
            if not changed:
                break

    # ----- layer 4: same effect in every candidate language -------------------------

    def _same_effect(self, statement: Statement) -> dict | None:
        effects = [statement.analyses[language].effect for language in statement.candidates]
        if any(effect is None for effect in effects):
            return None
        parsed = [json.loads(effect) for effect in effects]  # type: ignore[arg-type]
        return parsed[0] if all(item == parsed[0] for item in parsed) else None

    def _holds(self, statement: Statement, effect: dict) -> bool:
        """Whether what an effect takes for granted is certain at this statement.

        Storing an entry in a name does the same everywhere only if the name
        holds a plain dictionary; for a list or another object it does not.
        """
        return "store" not in effect or effect["store"] in self._dictionaries_before(statement.index)

    @staticmethod
    def _effect_names(effect: dict) -> tuple[set[str], set[str]]:
        """Variables a portable effect creates and uses."""
        writes: set[str] = set()
        reads: set[str] = set()

        def walk(value: object) -> None:
            if isinstance(value, dict):
                if "var" in value:
                    reads.add(value["var"])
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        if "assign" in effect:
            writes.add(effect["assign"])
        if "store" in effect:
            reads.add(effect["store"])
        walk(effect.get("to"))
        walk(effect.get("on"))
        return writes, reads

    def _mentions(self, statement: Statement, names: set[str]) -> set[str]:
        """Names from `names` that a statement uses or creates, in any language it may be."""
        found: set[str] = set()
        for language in statement.candidates or list(statement.analyses):
            analysis = statement.analyses.get(language)
            if analysis is not None and analysis.syntax.ok:
                found |= names & (analysis.reads | analysis.writes | analysis.deferred_reads)
        return found

    def _neighbour(self, statement: Statement) -> Statement | None:
        index = statement.index
        before = (other for other in reversed(self.statements[:index])
                  if other.status == "resolved" and other.language in statement.candidates)
        after = (other for other in self.statements[index + 1:]
                 if other.status == "resolved" and other.language in statement.candidates)
        return next(before, None) or next(after, None)

    def decide_same_effect(self) -> None:
        """Place statements whose language cannot change the result.

        A statement in the portable form does exactly the same thing in every
        candidate language. If it only touches `shared`, it simply joins the
        nearest decided code. If it creates or uses plain variables, every
        portable statement sharing those names is placed together, in the
        language of the other code that uses them. If that code is undecided,
        uses them in more than one language, or the file can create names
        invisibly (eval, star imports), Omnic still asks.
        """
        portable = {
            statement.index: effect
            for statement in self.statements
            if len(statement.candidates) > 1
            and not statement.conflict
            and statement.status == "unresolved"
            and (effect := self._same_effect(statement)) is not None
            and self._holds(statement, effect)
        }
        if not portable:
            return
        dynamic = any(
            analysis.dynamic_scope
            for statement in self.statements
            for analysis in statement.analyses.values()
        )
        builtin = set().union(*(self.builtins[adapter.name] for adapter in self.registry.detectable))
        names_of: dict[int, set[str]] = {}
        for index, effect in list(portable.items()):
            writes, reads = self._effect_names(effect)
            names = writes | reads
            if names and (dynamic or names & builtin or "shared" in names):
                del portable[index]
                continue
            names_of[index] = names

        # Group portable statements that share a variable.
        groups: list[list[int]] = []
        for index in sorted(portable):
            joined = [group for group in groups if any(names_of[index] & names_of[other] for other in group)]
            merged = [index]
            for group in joined:
                merged.extend(group)
                groups.remove(group)
            groups.append(sorted(merged))

        # Groups with variables first, so plain shared statements can follow them.
        for group in sorted(groups, key=lambda group: (not any(names_of[i] for i in group), group[0])):
            members = [self.statements[index] for index in group]
            names = set().union(*(names_of[index] for index in group))
            if not names:
                self._place_by_neighbour(members[0], portable[group[0]])
                continue
            self._place_group(members, names, group, portable)

    def _place_by_neighbour(self, statement: Statement, effect: dict) -> None:
        order = [adapter.name for adapter in self.registry]
        neighbour = self._neighbour(statement)
        if neighbour is not None:
            choice = neighbour.language
            where = f"the {self.display(choice)} code on line {neighbour.start_line}"
        else:
            choice = min(statement.candidates, key=order.index)
            where = f"{self.display(choice)}, the first language Omnic knows"
        names = " and ".join(self.display(language) for language in statement.candidates)
        statement.reasons.append(
            f"does exactly the same thing in {names}, so the language makes no difference; "
            f"it runs with {where}"
        )
        self._decide(statement, choice, "equivalent")  # type: ignore[arg-type]

    def _place_group(self, members: list[Statement], names: set[str],
                     group: list[int], portable: dict[int, dict]) -> None:
        listed = ", ".join(f"`{name}`" for name in sorted(names))
        users: dict[str, list[int]] = {}
        undecided: list[int] = []
        for other in self.statements:
            if other.index in group or other.status == "error":
                continue
            if not self._mentions(other, names):
                continue
            if other.status == "resolved" and other.language:
                users.setdefault(other.language, []).append(other.start_line)
            else:
                undecided.append(other.start_line)
        # Every variable the group reads must be created somewhere visible.
        created = set()
        for index in group:
            created |= self._effect_names(portable[index])[0]
        for other in self.statements:
            if other.index not in group and other.status == "resolved" and other.language:
                analysis = other.analyses.get(other.language)
                if analysis is not None:
                    created |= analysis.writes
        missing = sorted(set().union(*(self._effect_names(portable[i])[1] for i in group)) - created)

        def keep_asking(reason: str) -> None:
            for statement in members:
                statement.reasons.append(reason)

        if missing:
            keep_asking(f"it uses `{missing[0]}`, which no decided code creates")
            return
        candidates = set(members[0].candidates)
        for statement in members[1:]:
            candidates &= set(statement.candidates)
        # Python and JavaScript carry plain variables to each other, so these
        # statements do the same thing whichever one runs them and the
        # variable reaches the other language anyway.
        crossing = all(language in self._sharing for language in candidates | set(users))
        if undecided and not crossing:
            keep_asking(f"{listed} is also used on line {undecided[0]}, whose language is not decided")
            return
        if len(users) > 1 and not crossing:
            detail = " and ".join(
                f"{self.display(language)} (line {lines[0]})" for language, lines in users.items()
            )
            keep_asking(f"{listed} is used by both {detail} code")
            return
        if len(users) == 1 and not undecided:
            choice, lines = next(iter(users.items()))
            if choice not in candidates:
                keep_asking(f"{listed} is used by {self.display(choice)} code, which these lines cannot be")
                return
            why = (
                f"does exactly the same thing in every candidate language; it runs as "
                f"{self.display(choice)} because {listed} is used by the {self.display(choice)} "
                f"code on line {lines[0]}"
            )
        else:
            neighbour = self._neighbour(members[0])
            order = [adapter.name for adapter in self.registry]
            choice = neighbour.language if neighbour is not None and neighbour.language in candidates \
                else min(candidates, key=order.index)
            if users or undecided:
                why = (
                    f"does exactly the same thing in every candidate language, and {listed} is "
                    f"carried between the languages that use it, so the language makes no "
                    f"difference; it runs as {self.display(choice)}"
                )
            else:
                why = (
                    f"does exactly the same thing in every candidate language, and no other code uses "
                    f"{listed}, so the language makes no difference; it runs as {self.display(choice)}"
                )
        for statement in members:
            statement.reasons.append(why)
            self._decide(statement, choice, "equivalent")  # type: ignore[arg-type]

    # ----- layer 5: optional classifier ---------------------------------------------

    def classify(self, classifier: Classifier) -> None:
        requests = 0
        for index, statement in enumerate(self.statements):
            if len(statement.candidates) < 2 or statement.conflict or statement.status == "error":
                continue
            if requests >= CLASSIFIER_MAX_REQUESTS:
                statement.reasons.append(
                    f"the classifier was not asked: the limit of {CLASSIFIER_MAX_REQUESTS} "
                    "requests per run was reached"
                )
                continue
            requests += 1
            before = self.statements[max(0, index - CONTEXT_STATEMENTS) : index]
            after = self.statements[index + 1 : index + 1 + CONTEXT_STATEMENTS]
            request = ClassifyRequest(
                statement=statement.text,
                line=statement.start_line,
                candidates=tuple(statement.candidates),
                before=tuple((s.text, s.language) for s in before),
                after=tuple((s.text, s.language) for s in after),
            )
            try:
                answer = classifier.classify(request)
            except ClassifierError as error:
                statement.reasons.append(f"the classifier gave no usable answer: {error}")
                continue
            statement.classifier_confidence = answer.confidence
            if answer.language not in statement.candidates:
                statement.reasons.append(
                    f"the classifier answered {answer.language!r}, which is not one of the candidates"
                )
            elif answer.confidence < CLASSIFIER_MIN_CONFIDENCE:
                statement.reasons.append(
                    f"the classifier suggested {self.display(answer.language)} but reported "
                    f"confidence {answer.confidence:.2f}, below the {CLASSIFIER_MIN_CONFIDENCE} "
                    "needed to accept it"
                )
            else:
                statement.reasons.append(
                    f"chosen by the classifier `{classifier.name}` "
                    f"(it reported confidence {answer.confidence:.2f}; "
                    "that is the service's own figure, not a measured accuracy)"
                )
                self._decide(statement, answer.language, "classifier")

    # ----- layer 6: prediction from nearby code ---------------------------------------

    PREDICT_NEIGHBOUR = 3  # weight of each decided neighbour in that language
    PREDICT_CLUE = {"likely": 2, "hint": 1}
    PREDICT_NAMES = 10  # a name only this language is known to have outweighs position
    PREDICT_MINIMUM = 4  # the winner needs at least this much support...
    PREDICT_MARGIN = 3  # ...and this much more than the runner-up

    def _settled_neighbour(self, statement: Statement, step: int) -> Statement | None:
        """The nearest statement before (-1) or after (+1) decided without prediction."""
        index = statement.index + step
        while 0 <= index < len(self.statements):
            other = self.statements[index]
            if other.status == "resolved" and other.method != "predicted":
                return other
            index += step
        return None

    def _name_users(self, statement: Statement, name: str) -> dict[str, int]:
        """Languages of the other statements decided without prediction that mention `name`.

        Predictions never support each other, so a predicted statement is not counted.
        """
        users: dict[str, int] = {}
        for other in self.statements:
            if (other is statement or other.status != "resolved" or other.language is None
                    or other.method == "predicted"):
                continue
            analysis = other.analyses.get(other.language)
            if analysis is not None and name in analysis.reads | analysis.writes | analysis.deferred_reads:
                users.setdefault(other.language, other.start_line)
        return users

    def predict(self) -> None:
        """Predict the language of statements nothing else could decide.

        Support for a language comes from the code around the statement and
        from clues inside it. These are rules of thumb, so the result is
        always labelled as a prediction, never as a certainty, and Omnic still
        asks when the support is weak or split.
        """
        for statement in self.statements:
            if statement.status != "unresolved" or statement.conflict or len(statement.candidates) < 2:
                continue
            support = {language: 0 for language in statement.candidates}
            why: dict[str, list[str]] = {language: [] for language in statement.candidates}
            for step, side in ((-1, "before"), (1, "after")):
                neighbour = self._settled_neighbour(statement, step)
                if neighbour is not None and neighbour.language in support:
                    support[neighbour.language] += self.PREDICT_NEIGHBOUR
                    why[neighbour.language].append(
                        f"the code {side} it (line {neighbour.start_line}) is {self.display(neighbour.language)}"
                    )
            for language in statement.candidates:
                for item in statement.analyses[language].evidence:
                    weight = self.PREDICT_CLUE.get(item.strength)
                    if weight:
                        support[language] += weight
                        why[language].append(item.reason)
            # Names. The firm rule gives up for a language whose code can
            # create names invisibly (eval, star imports). As a prediction it
            # still counts: a name with no visible definition there is far
            # more likely to belong to the language that is known to have it.
            unknown = {
                language: sorted(
                    name for name in statement.analyses[language].reads
                    if not self._visibly_exists(statement.index, language, name)
                )
                for language in statement.candidates
            }
            knowing = [language for language in statement.candidates if not unknown[language]]
            if len(knowing) == 1 and any(unknown.values()):
                language = knowing[0]
                other = next(item for item in statement.candidates if unknown[item])
                support[language] += self.PREDICT_NAMES
                why[language].append(
                    f"{self._origin(statement.index, unknown[other][0], other)}, and nothing visible "
                    f"defines it in {self.display(other)}"
                )
            # Plain variables cross between Python and JavaScript, so a name
            # defined here proves nothing. But a variable that only one
            # language's code uses most likely stays in that language. When
            # both languages use it, it is evidence of nothing.
            names = sorted(
                {name
                 for language in statement.candidates
                 for name in statement.analyses[language].reads | statement.analyses[language].writes
                 if name != SHARED_NAME and not any(name in self.builtins[other] for other in self.builtins)}
            )
            for name in names:
                users = self._name_users(statement, name)
                if len(users) == 1:
                    (user, line), = users.items()
                    if user in support:
                        support[user] += self.PREDICT_NAMES
                        why[user].append(
                            f"`{name}` is used by the {self.display(user)} code on line {line}, "
                            "and by no code in another language"
                        )
                        break
            ranked = sorted(support.items(), key=lambda pair: pair[1], reverse=True)
            (best, best_support), (_, second_support) = ranked[0], ranked[1]
            if best_support >= self.PREDICT_MINIMUM and best_support - second_support >= self.PREDICT_MARGIN:
                statement.reasons.append(
                    f"predicted {self.display(best)} from nearby code and clues: "
                    + "; ".join(why[best])
                )
                self._decide(statement, best, "predicted")
            else:
                found = [f"{self.display(language)}: " + "; ".join(reasons)
                         for language, reasons in why.items() if reasons]
                statement.reasons.append(
                    "Omnic could not predict it with enough support"
                    + (" (" + " | ".join(found) + ")" if found else "")
                )

    # ----- what is left -----------------------------------------------------------

    def describe_unresolved(self) -> None:
        for statement in self.statements:
            if statement.method == "predicted":
                for language in [statement.language]:
                    statement.notes.extend(
                        f"In {self.display(language)}: {note}"  # type: ignore[arg-type]
                        for note in statement.analyses[language].notes  # type: ignore[index]
                    )
                continue
            if statement.status != "unresolved":
                continue
            names = " and ".join(self.display(language) for language in statement.candidates)
            if not statement.conflict:
                statement.reasons.insert(
                    0, f"valid as {names}, and nothing in it rules either one out"
                )
            for language in statement.candidates:
                analysis = statement.analyses[language]
                statement.hints.extend(
                    f"{self.display(language)} hint: {e.reason}"
                    for e in analysis.evidence if e.strength == "hint"
                )
                statement.notes.extend(
                    f"In {self.display(language)}: {note}" for note in analysis.notes
                )

    def guess(self) -> None:
        """Permissive mode only: pick something for each unresolved statement."""
        order = [adapter.name for adapter in self.registry]
        for index, statement in enumerate(self.statements):
            if statement.status != "unresolved" or not statement.candidates:
                continue
            hint_counts = {
                language: len(statement.analyses[language].evidence)
                for language in statement.candidates
            }
            best = max(hint_counts.values())
            leaders = [language for language, count in hint_counts.items() if count == best]
            if best > 0 and len(leaders) == 1:
                choice, why = leaders[0], "style hints"
            else:
                choice, why = None, ""
                neighbours = [*reversed(self.statements[:index]), *self.statements[index + 1 :]]
                for other in neighbours:
                    if other.status == "resolved" and other.language in statement.candidates:
                        choice = other.language
                        why = f"the nearest decided statement (line {other.start_line})"
                        break
                if choice is None:
                    choice = min(statement.candidates, key=order.index)
                    why = "adapter order, with no other clue"
            statement.reasons.append(f"guessed {self.display(choice)} from {why}")
            statement.language = choice
            statement.method = "guess"
            statement.status = "guessed"


def detect(
    statements: list[Statement],
    registry: Registry,
    *,
    permissive: bool = False,
    classifier: Classifier | None = None,
    predict: bool = True,
) -> None:
    """Fill in language, method, status, and reasons for every statement."""
    detector = Detector(statements, registry)
    detector.explicit_and_syntax()
    if any(len(s.candidates) > 1 for s in statements):
        detector.local_evidence()
        detector.decide_same_effect()
        if classifier is not None:
            detector.classify(classifier)
        if predict:
            detector.predict()
    detector.describe_unresolved()
    if permissive:
        detector.guess()
