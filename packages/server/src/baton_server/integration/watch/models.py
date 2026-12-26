"""The request body of ``postWatchEvents``, as contracts/openapi.yaml defines it: ``WatchEventBatch`` of
``WatchObservation``. Unknown fields are refused (``additionalProperties: false``); the service reads the validated
body as plain JSON and applies the rules the schema cannot say (a rename's old path, a session only with an agent
signal, wire paths)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from baton_server.shared.web.representation import ClientTime

SHA = r"^[0-9a-f]{40}([0-9a-f]{24})?$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def wire(self) -> dict[str, Any]:
        """The body as JSON, with the contract's field names."""
        return self.model_dump(mode="json", exclude_unset=True)


class WatchObservationBody(Strict):
    client_seq: Annotated[int, Field(ge=1, le=2**53 - 1)]
    source: Annotated[str, Field(pattern=r"^src_[0-9a-hjkmnp-tv-z]{26}$")]
    event: Literal["saved", "created", "renamed", "deleted", "metadata_changed"]
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    from_path: Annotated[str | None, Field(min_length=1, max_length=4096)] = None
    content_hash: Annotated[str | None, Field(pattern=SHA)] = None
    size: Annotated[int | None, Field(ge=0, le=2**53 - 1)] = None
    placeholder: bool = False
    signal: Literal["agent_report", "agent_claim", "office_lock", "sync_client", "unattributed"]
    session: Annotated[str | None, Field(pattern=r"^ses_[0-9a-hjkmnp-tv-z]{26}$")] = None
    client_time: ClientTime | None = None
    outage: bool = False


class WatchEventBatchBody(Strict):
    observations: Annotated[list[WatchObservationBody], Field(min_length=1, max_length=500)]
