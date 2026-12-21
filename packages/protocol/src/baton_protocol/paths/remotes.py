"""The normalized remote URL of a git source (R2.2).

Host and path in lowercase, without the scheme, the user, the port and a trailing ``.git``:
``git@github.com:Acme/payments.git`` and ``https://github.com/acme/payments`` are both ``github.com/acme/payments``.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from baton_protocol.paths.errors import InvalidResourceError
from baton_protocol.paths.text import has_control, nfc

_SCP_LIKE = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?P<path>(?!//).*)$")


def normalize_remote(remote: str) -> str:
    """The source key of a git remote; raises ``InvalidResourceError`` for a local path or a URL without one."""
    text = nfc(remote.strip())
    if not text or has_control(text) or " " in text or len(text) > 2048:
        raise InvalidResourceError("remote", "the remote URL is empty, too long or holds spaces or controls")
    if "://" in text:
        parts = urlsplit(text)
        if parts.scheme.lower() == "file" or not parts.hostname:
            raise InvalidResourceError("remote", "a local repository has no remote to normalize")
        host, path = parts.hostname, parts.path
    else:
        match = _SCP_LIKE.match(text)
        if match is None:
            raise InvalidResourceError("remote", "the remote is neither a URL nor host:path")
        host, path = match.group("host"), match.group("path")
        if len(host) == 1:
            raise InvalidResourceError("remote", "a drive letter path is a local repository, not a remote")
    segments = [segment for segment in path.split("/") if segment]
    if segments and segments[-1].lower().endswith(".git"):
        segments[-1] = segments[-1][: -len(".git")]
    segments = [segment for segment in segments if segment]
    if not segments:
        raise InvalidResourceError("remote", "the remote URL names no repository path")
    return "/".join([host.lower(), *(segment.lower() for segment in segments)])
