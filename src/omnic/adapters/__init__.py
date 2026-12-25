"""Language adapters and the registry that looks them up by name."""

from __future__ import annotations

from typing import Iterable, Iterator

from omnic.adapters.base import LanguageAdapter


class Registry:
    """The set of languages available to one command.

    Order matters in one place only: in permissive mode a guess with no other
    clue falls back to the first adapter.
    """

    def __init__(self, adapters: Iterable[LanguageAdapter]) -> None:
        self._adapters = list(adapters)
        self._by_name: dict[str, LanguageAdapter] = {}
        for adapter in self._adapters:
            for name in adapter.all_names:
                key = name.lower()
                if key in self._by_name:
                    raise ValueError(f"Two adapters claim the language name {name!r}.")
                self._by_name[key] = adapter

    def __iter__(self) -> Iterator[LanguageAdapter]:
        return iter(self._adapters)

    def __len__(self) -> int:
        return len(self._adapters)

    def find(self, name: str) -> LanguageAdapter | None:
        """Look an adapter up by its name or one of its aliases."""
        return self._by_name.get(name.lower())

    def get(self, name: str) -> LanguageAdapter:
        adapter = self.find(name)
        if adapter is None:
            raise KeyError(name)
        return adapter

    @property
    def known_names(self) -> list[str]:
        return sorted(self._by_name)

    @property
    def taggable(self) -> list[LanguageAdapter]:
        """Adapters whose statements can carry an inline tag."""
        return [adapter for adapter in self.detectable if adapter.tag_marker is not None]

    @property
    def detectable(self) -> list[LanguageAdapter]:
        """Adapters that take part in detection for unlabelled lines."""
        return [adapter for adapter in self._adapters if adapter.detectable]

    def close(self) -> None:
        for adapter in self._adapters:
            try:
                adapter.close()
            except Exception:
                pass

    def __enter__(self) -> "Registry":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def default_registry() -> Registry:
    """The adapters that ship with this release."""
    from omnic.adapters.c_adapter import CAdapter
    from omnic.adapters.content_adapters import CssAdapter, HtmlAdapter
    from omnic.adapters.javascript_adapter import JavaScriptAdapter
    from omnic.adapters.python_adapter import PythonAdapter

    return Registry([PythonAdapter(), JavaScriptAdapter(), CAdapter(), HtmlAdapter(), CssAdapter()])


__all__ = ["LanguageAdapter", "Registry", "default_registry"]
