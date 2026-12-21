"""Every persistence class implements every method of the ports it subclasses.

A port is a ``Protocol``; a repository that subclasses it and leaves a method out inherits the protocol's body
(``...``), which answers None at run time instead of failing: a caller then sees "no such session" or iterates
None. This walks every class of the ``adapters/persistence`` and ``shared/persistence`` packages and fails for
each port method that only a protocol defines.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from typing import Any

import baton_server

PACKAGES = ("adapters.persistence", "shared.persistence")


def _persistence_modules() -> list[Any]:
    modules = []
    for info in pkgutil.walk_packages(baton_server.__path__, prefix="baton_server."):
        if any(f".{package}." in f"{info.name}." for package in PACKAGES) and not info.ispkg:
            modules.append(importlib.import_module(info.name))
    return modules


def _is_protocol(cls: type) -> bool:
    return bool(getattr(cls, "_is_protocol", False))


def _unimplemented(cls: type) -> list[str]:
    missing = []
    for port in cls.__mro__[1:]:
        if not _is_protocol(port) or port.__module__ == "typing":
            continue
        for name, member in vars(port).items():
            if name.startswith("_") or not inspect.isfunction(member):
                continue
            owner = next(klass for klass in cls.__mro__ if name in vars(klass))
            if _is_protocol(owner):
                missing.append(f"{port.__qualname__}.{name}")
    return sorted(set(missing))


def test_every_persistence_class_implements_the_methods_of_its_ports() -> None:
    found: dict[str, list[str]] = {}
    checked = 0
    for module in _persistence_modules():
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or _is_protocol(cls):
                continue
            if not any(_is_protocol(base) for base in cls.__mro__[1:] if base.__module__ != "typing"):
                continue
            checked += 1
            missing = _unimplemented(cls)
            if missing:
                found[f"{module.__name__}.{cls.__name__}"] = missing
    assert checked >= 40, f"only {checked} persistence classes implement ports: the walk missed modules"
    assert found == {}
