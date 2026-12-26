"""pyfly's stereotypes (``@repository``, ``@service``, ``@component``, ``@rest_controller`` and the others) mark
classes: the container registers a bean for each marked class. A marked module-level function is a decorator that
lost its class, as when a helper is inserted between a class's decorators and its ``class`` line: no bean then
implements the port, and the application does not start (``NoSuchBeanError``)."""

import importlib
import inspect
import pkgutil

import baton_server


def test_no_module_level_function_carries_a_pyfly_stereotype() -> None:
    marked: list[str] = []
    for info in pkgutil.walk_packages(baton_server.__path__, prefix="baton_server."):
        module = importlib.import_module(info.name)
        for name, function in inspect.getmembers(module, inspect.isfunction):
            stereotype = getattr(function, "__pyfly_stereotype__", None)
            if function.__module__ == module.__name__ and stereotype:
                marked.append(f"{module.__name__}.{name} ({stereotype})")
    assert marked == []
