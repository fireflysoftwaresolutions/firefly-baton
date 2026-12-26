"""Shared steps of the tool functions: tool arguments into the REST operations' body models, and the lines that
describe the records most tools answer (claims, sessions, people)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from baton_server.shared.kernel.errors import ValidationFailed


def model[M: BaseModel](kind: type[M], values: Mapping[str, Any], pointer: str = "") -> M:
    """``values`` as the REST operation's body model; what the model refuses answers 422 with the pointer."""
    try:
        return kind.model_validate(dict(values))
    except ValidationError as error:
        errors = [
            (pointer + "/" + "/".join(str(part) for part in item["loc"]), str(item["msg"])) for item in error.errors()
        ]
        raise ValidationFailed(
            f"The arguments do not fit at {errors[0][0] or '/'}: {errors[0][1]}", errors=errors[:20]
        ) from None


def present(values: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments that were given (a model's defaults apply to the rest)."""
    return {key: value for key, value in values.items() if value is not None}
