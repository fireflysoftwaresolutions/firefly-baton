"""The ``baton`` command's entry point.

Hook commands are dispatched before anything else is imported: ``baton hook <host> <event>`` and
``baton git-hook <event>`` load only the standard library, ``baton_protocol`` and ``baton_cli.hook`` until they reach
the network (lint-imports rule 6). Every other command loads the full CLI.
"""

from __future__ import annotations

import sys
import time


def main(argv: list[str] | None = None) -> int:
    started = time.monotonic()  # a hook's budget counts from here, before its own imports (NFR-4)
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["hook"]:
        from baton_cli.hook.entry import main as hook

        return hook(arguments[1:], started=started)
    if arguments[:1] == ["git-hook"]:
        from baton_cli.hook.git_hook import main as git_hook

        return git_hook(arguments[1:])
    _replace_what_the_code_page_lacks()
    from baton_cli.cli import run

    return run(arguments)


def _replace_what_the_code_page_lacks() -> None:
    """Output redirected on Windows is written in the code page (cp1252 and the like), which lacks characters such as
    ✓ or a name in another script: those become ``?`` instead of stopping the command halfway (``--json`` escapes
    them instead, so its data stays exact). A UTF-8 stream is left as it is."""
    for stream in (sys.stdout, sys.stderr):
        encoding = str(getattr(stream, "encoding", None) or "utf-8").lower().replace("-", "").replace("_", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if encoding != "utf8" and callable(reconfigure):
            reconfigure(errors="replace")


if __name__ == "__main__":
    sys.exit(main())
