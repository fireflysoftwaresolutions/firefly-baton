"""``baton.mcp.*``: the MCP endpoint's transport bounds and the live board's file (contracts/mcp.md "Transport").

Allowed hosts and origins are explicit: unset, they are the host and the origin of ``baton.public-url``, the
deployment's canonical resource. A connector reaches ``/mcp`` from its vendor's servers, which send the public host
and usually no ``Origin``; a browser page of another origin is refused (DNS rebinding).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pyfly.container import component
from pyfly.core import config_properties

from baton_server.configuration import REPOSITORY_CONTRACTS

# The live board the Frontend engineer's build writes: one file with its script, styles and fonts inlined.
DEVELOPMENT_BOARD = REPOSITORY_CONTRACTS.parent / "console" / "dist" / "live-board" / "mcp-app" / "index.html"
IMAGE_BOARD = Path("/app/mcp-app/index.html")


def _listed(value: object) -> tuple[str, ...]:
    entries = value if isinstance(value, list | tuple) else str(value or "").split(",")
    return tuple(str(entry).strip() for entry in entries if str(entry).strip())


@component
@config_properties("baton.mcp")
class McpProperties(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    max_request_body: int = Field(default=65536, gt=0, le=1_048_576)
    max_sessions: int = Field(default=1024, gt=0)
    session_idle_seconds: int = Field(default=1800, gt=0)
    board_html: str | None = None

    @field_validator("allowed_hosts", "allowed_origins", mode="before")
    @classmethod
    def _comma_list(cls, value: object) -> tuple[str, ...]:
        return _listed(value)

    @field_validator("board_html", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    def hosts(self, public_url: str) -> list[str]:
        if self.allowed_hosts:
            return list(self.allowed_hosts)
        parts = urlsplit(public_url)
        return [parts.netloc]

    def origins(self, public_url: str) -> list[str]:
        if self.allowed_origins:
            return list(self.allowed_origins)
        parts = urlsplit(public_url)
        return [f"{parts.scheme}://{parts.netloc}"]

    def board_file(self) -> Path:
        if self.board_html is not None:
            return Path(self.board_html.strip())
        return IMAGE_BOARD if IMAGE_BOARD.is_file() else DEVELOPMENT_BOARD
