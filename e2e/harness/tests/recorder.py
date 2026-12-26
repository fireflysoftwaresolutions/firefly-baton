"""A stand-in ``baton`` program for the harness's own tests: it records how it was started and answers as told.

``E2E_RECORD`` names a JSON-lines file that gets one line per run (argv, stdin, working directory, the host and baton
variables); ``E2E_BEHAVIOR`` names a JSON file mapping the hook's argument word (``pre-tool``) to what to do: print
``stdout``, wait ``seconds`` before answering (a hook that outlives its timeout), exit with ``exit``, or append
``env_line`` to ``CLAUDE_ENV_FILE`` as a session-start hook may.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

WATCHED = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_ENV_FILE",
    "CODEX_HOME",
    "CODEX_THREAD_ID",
    "BATON_URL",
    "BATON_TOKEN",
    "BATON_DATA_DIR",
    "GIT_CONFIG_GLOBAL",
)


def main() -> int:
    stdin = sys.stdin.buffer.read().decode("utf-8")
    record = {
        "argv": sys.argv[1:],
        "stdin": stdin,
        "cwd": os.getcwd(),
        "env": {name: os.environ.get(name) for name in WATCHED},
    }
    with Path(os.environ["E2E_RECORD"]).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")
    behavior = json.loads(Path(os.environ["E2E_BEHAVIOR"]).read_text(encoding="utf-8"))
    action = behavior.get(sys.argv[3] if len(sys.argv) > 3 else "", {})
    if "env_line" in action:
        with Path(os.environ["CLAUDE_ENV_FILE"]).open("a", encoding="utf-8") as stream:
            stream.write(action["env_line"] + "\n")
    time.sleep(float(action.get("seconds", 0)))
    sys.stdout.write(action.get("stdout", "{}"))
    sys.stdout.flush()
    return int(action.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
