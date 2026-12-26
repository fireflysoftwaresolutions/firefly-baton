"""What identity's controllers share: the ``@pre_authorize`` expressions of the contract's roles, the TypeID path
convertor, sending queries, answers with their ETag, and the login cookie.

Path parameters are declared ``{name:typeid}``: a TypeID never holds ``:``, so ``/v1/members/{id}`` cannot swallow
``/v1/members/{id}:merge-preview`` whatever order the routes are registered in, and a malformed id answers 404.
"""

from __future__ import annotations

import re
from typing import Any

from pyfly.cqrs import Query, QueryBus
from pyfly.cqrs.exceptions import QueryProcessingException
from starlette.convertors import Convertor, register_url_convertor
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from baton_server.configuration import BatonProperties
from baton_server.identity.domain.console import LOGIN_LIFETIME
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.versions import etag
from baton_server.shared.web.commands import Answer
from baton_server.shared.web.principal import ADMIN_ROLE_PERMISSION, scope_expression
from baton_server.shared.web.problems import unwrap

PUBLIC = "permitAll"
AUTHENTICATED = scope_expression()
READ = scope_expression(Scope.READ)
WORK = scope_expression(Scope.WORK)
ADMIN_SCOPE = scope_expression(Scope.ADMIN)
"""``admin`` scope for an operation whose role is not exactly ``admin`` (``admin or team lead``)."""
ADMIN = f"{ADMIN_SCOPE} and hasPermission('{ADMIN_ROLE_PERMISSION}')"
READ_BY_ADMIN = f"{READ} and hasPermission('{ADMIN_ROLE_PERMISSION}')"

TYPEID_PATTERN = r"[a-z]{2,8}_[0-7][0-9a-hjkmnp-tv-z]{25}"


class TypeIdConvertor(Convertor[str]):
    regex = TYPEID_PATTERN

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        if not re.fullmatch(TYPEID_PATTERN, value):
            raise ValueError("not a TypeID")
        return value


register_url_convertor("typeid", TypeIdConvertor())


async def ask[R](queries: QueryBus, query: Query[R]) -> R:
    """Send a query; the bus's wrapper is removed so the problem advice answers the refusal itself."""
    try:
        return await queries.query(query)
    except QueryProcessingException as wrapped:
        raise unwrap(wrapped) from wrapped


def versioned(body: dict[str, Any], version: int, status: int = 200) -> Answer:
    return Answer(body, status, {"ETag": etag(version)})


def json_answer(answer: Answer) -> JSONResponse:
    return JSONResponse(answer.body, status_code=answer.status, headers=dict(answer.headers))


def login_cookie_name(properties: BatonProperties) -> str:
    """The login cookie: the browser secret of the sign-in this browser started, which the callback requires."""
    return "__Host-baton_login" if properties.secure_origin else "baton_login"


def set_login_cookie(response: Response, properties: BatonProperties, browser: str) -> None:
    """Every start of a sign-in through a provider (``consoleLogin``, ``startMyIdentityLink``,
    ``testIdentityProvider``) binds its callback to this browser: ``HttpOnly``, ``SameSite=Lax`` (the provider's
    redirect back is a top-level navigation from another site), ``Path=/``, ``Secure`` with the ``__Host-`` name on an
    HTTPS origin, for the attempt's 10 minutes. A later start in the same browser replaces it."""
    response.set_cookie(
        login_cookie_name(properties),
        browser,
        max_age=int(LOGIN_LIFETIME.total_seconds()),
        path="/",
        secure=properties.secure_origin,
        httponly=True,
        samesite="lax",
    )


def login_cookie(request: Request, properties: BatonProperties) -> str | None:
    return request.cookies.get(login_cookie_name(properties))


def clear_login_cookie(response: Response, properties: BatonProperties) -> None:
    response.delete_cookie(
        login_cookie_name(properties), path="/", secure=properties.secure_origin, httponly=True, samesite="lax"
    )
