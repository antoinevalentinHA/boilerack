"""Transitional support for the French names used before 0.1.0.

The public Python names were translated once, before the first release. The former names
keep working so that existing callers do not break; each use raises a `DeprecationWarning`
naming the replacement. Internal module: nothing here is part of the public interface.
"""

from __future__ import annotations

import functools
import warnings
from typing import Any, Callable, Iterable, Mapping, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def warn_renamed(old: str, new: str, *, stacklevel: int = 3) -> None:
    """Warn that `old` is the former name of `new`."""
    warnings.warn(
        f"{old} is deprecated, use {new}", DeprecationWarning, stacklevel=stacklevel
    )


def renamed_parameter(old: str, new: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Accept the keyword argument `old` as an alias of `new`.

    The signature seen by `inspect` and by type checkers stays the current one.
    """

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            if old in kwargs:
                if new in kwargs:
                    raise TypeError(
                        f"{function.__qualname__}() got both {new!r} and its former name {old!r}"
                    )
                warn_renamed(f"parameter {old!r} of {function.__qualname__}()", repr(new))
                kwargs[new] = kwargs.pop(old)
            return function(*args, **kwargs)

        return wrapper

    return decorate


def resolve_renamed(
    module: str, namespace: Mapping[str, Any], renamed: Iterable[tuple[str, str]], name: str
) -> Any:
    """Body of a module `__getattr__`: resolve a former name to the current object."""
    for old, new in renamed:
        if name == old:
            warn_renamed(f"{module}.{old}", f"{module}.{new}", stacklevel=4)
            return namespace[new]
    raise AttributeError(f"module {module!r} has no attribute {name!r}")
