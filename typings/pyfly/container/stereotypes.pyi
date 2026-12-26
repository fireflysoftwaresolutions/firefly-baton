"""Types for pyfly's stereotype decorators, which pyfly itself annotates as ``Callable[..., Any]``.

With that annotation every class decorated with ``@service``, ``@component`` or another stereotype is ``Any`` to the
type checker, so a call to a method a published API does not have passes unchecked. Each stereotype returns the class
it decorates, as pyfly's own overloads say; this partial stub (``typings/pyfly/py.typed``) states it for pyright and
leaves the rest of pyfly to its sources.
"""

from collections.abc import Callable
from typing import TypeVar, overload

from pyfly.container.types import ScopeSpec

_C = TypeVar("_C", bound=type)

class _Stereotype:
    @overload
    def __call__(self, cls: _C, /) -> _C: ...
    @overload
    def __call__(
        self,
        *,
        name: str = "",
        scope: ScopeSpec = ...,
        profile: str = "",
        condition: Callable[..., bool] | None = None,
    ) -> Callable[[_C], _C]: ...

component: _Stereotype
service: _Stereotype
repository: _Stereotype
controller: _Stereotype
rest_controller: _Stereotype
configuration: _Stereotype
shell_component: _Stereotype
controller_advice: _Stereotype
