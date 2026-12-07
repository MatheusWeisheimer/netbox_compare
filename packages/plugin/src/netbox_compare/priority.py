"""Module priority as set in the UI. Pure: no Django, no NetBox."""

from __future__ import annotations

from collections.abc import Callable, Sequence


def apply_order[T](items: Sequence[T], saved: Sequence[str], name: Callable[[T], str]) -> list[T]:
    """``items`` sorted by the saved names. Items without a saved position go last, in the
    order they were given (the configuration file's)."""
    rank = {n: i for i, n in enumerate(saved)}
    return sorted(items, key=lambda item: rank.get(name(item), len(rank)))


def move(names: Sequence[str], name: str, up: bool) -> list[str]:
    """``names`` with ``name`` swapped with its neighbor; unchanged at either end."""
    out = list(dict.fromkeys(names))
    if name in out:
        i = out.index(name)
        j = i - 1 if up else i + 1
        if 0 <= j < len(out):
            out[i], out[j] = out[j], out[i]
    return out
