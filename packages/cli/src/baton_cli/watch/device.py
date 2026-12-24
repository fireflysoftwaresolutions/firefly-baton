"""The device token the watcher reports with, for the server of each folder (R47.1).

The watcher acts as the member's device, never as an agent session: it reads the device token of the folder's
server from the credential store (``BATON_TOKEN`` stands in, as for every command) and rotates it when due, as
commands do.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path

from baton_cli.context import NOT_SIGNED_IN, CommandError
from baton_cli.hook.origin import environment_token
from baton_cli.hook.secrets import device_item, read_secret


def device_token(data: Path, origin: str, environment: Mapping[str, str]) -> str:
    named = environment_token(environment)
    if named:
        return named
    token = read_secret(device_item(origin), environment)
    if not token:
        raise CommandError(f"{NOT_SIGNED_IN} (this device has no token for {origin})")
    from baton_cli.hook.rotation import rotate_if_due

    return rotate_if_due(data, origin, token, dict(environment), now=time.time(), budget=5.0)
