"""The import-linter contracts of the root pyproject.toml, run against a small tree that follows the layout.

Each case adds one import that breaks one dependency rule of docs/architecture/layout.md and checks that
``lint-imports`` names that rule. The tree shadows the installed workspace packages through PYTHONPATH, so these
tests check the real configuration, not a copy of it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.import_contracts import deferred_import_lines

ROOT = Path(__file__).resolve().parents[2]

# A tree in which every import is legal: same-context layers, published cross-context modules, database libraries
# in persistence adapters, and lazy or type-only imports where only load-time imports are restricted.
LEGAL_TREE = {
    "baton_protocol/__init__.py": "import json\n",
    "baton_protocol/paths.py": "import unicodedata\nfrom baton_protocol import canonical\n",
    "baton_protocol/canonical.py": "import hashlib\n",
    "baton_server/__init__.py": "",
    "baton_server/app.py": "import pyfly\nfrom baton_server.identity.adapters.web import routes\n",
    "baton_server/shared/__init__.py": "",
    "baton_server/shared/kernel/__init__.py": (
        "import dataclasses\nfrom baton_protocol import ids\nfrom pyfly.kernel import ConflictException\n"
    ),
    "baton_server/shared/persistence/__init__.py": "import sqlalchemy\nimport asyncpg\n",
    "baton_server/identity/__init__.py": "",
    "baton_server/identity/domain/__init__.py": "",
    "baton_server/identity/domain/model.py": (
        "import enum\nfrom baton_server.shared.kernel import ids\nfrom baton_protocol import paths\n"
        "from pyfly.domain import AggregateRoot\nimport pyfly.kernel.exceptions\n"
    ),
    "baton_server/identity/domain/events.py": "from baton_server.identity.domain import model\n",
    "baton_server/identity/application/__init__.py": "",
    "baton_server/identity/application/api.py": "from baton_server.identity.application import handlers\n",
    "baton_server/identity/application/handlers.py": (
        "from baton_server.identity.domain import model\n"
        "from baton_server.work.application import api\n"
        "from baton_server.work.domain.events import item_done\n"
        "from baton_server.registry.application import api as registry\n"
    ),
    "baton_server/identity/adapters/__init__.py": "",
    "baton_server/identity/adapters/persistence/__init__.py": "",
    "baton_server/identity/adapters/persistence/repository.py": (
        "import sqlalchemy\nfrom baton_server.identity.application import handlers\n"
    ),
    "baton_server/identity/adapters/web/__init__.py": "",
    "baton_server/identity/adapters/web/routes.py": (
        "import fastapi\nfrom baton_server.identity.application import api\n"
    ),
    "baton_server/work/__init__.py": "",
    "baton_server/work/domain/__init__.py": "",
    "baton_server/work/domain/events/__init__.py": "",
    "baton_server/work/domain/events/item_done.py": "",
    "baton_server/work/application/__init__.py": "",
    "baton_server/work/application/api.py": "from baton_server.work.application import handlers\n",
    "baton_server/work/application/handlers.py": "",
    "baton_server/registry/__init__.py": "",
    "baton_server/registry/application/__init__.py": "",
    "baton_server/registry/application/api.py": "from baton_server.registry.application import loading\n",
    "baton_server/registry/application/loading.py": "",
    "baton_sdk/__init__.py": "import httpx\nfrom baton_protocol import paths\n",
    "baton_sdk/integrations/__init__.py": "",
    "baton_sdk/integrations/claude_agent_sdk.py": (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    import claude_agent_sdk\n"
        "def hooks():\n"
        "    import claude_agent_sdk\n"
        "    return claude_agent_sdk\n"
    ),
    "baton_cli/__init__.py": "import keyring\n",
    "baton_cli/hook/__init__.py": (
        "import sys\nfrom baton_protocol import paths\nfrom baton_cli.hook import answers\n"
        "def send():\n"
        "    import httpx\n"
        "    return httpx\n"
    ),
    "baton_cli/hook/answers.py": "import json\n",
    "baton_import/__init__.py": "import baton_sdk\n",
}

# One illegal import per rule: (rule number, file, line added to the legal tree).
VIOLATIONS = [
    pytest.param(
        1,
        "baton_server/identity/application/handlers.py",
        "from baton_server.identity.adapters.web import routes",
        id="1-application-imports-adapters",
    ),
    pytest.param(2, "baton_server/identity/domain/model.py", "import pydantic", id="2-domain-imports-a-framework"),
    pytest.param(
        3,
        "baton_server/identity/application/handlers.py",
        "from baton_server.work.application import handlers",
        id="3-context-imports-another-contexts-internals",
    ),
    pytest.param(
        3,
        "baton_server/identity/application/handlers.py",
        "from baton_server.registry.application import loading",
        id="3-context-imports-the-registrys-internals",
    ),
    pytest.param(
        2,
        "baton_server/identity/domain/model.py",
        "from pyfly.web import rest_controller",
        id="2-domain-imports-pyfly-web",
    ),
    pytest.param(4, "baton_server/shared/kernel/__init__.py", "import pyfly", id="4-kernel-imports-pyfly"),
    pytest.param(
        4, "baton_server/shared/kernel/__init__.py", "from pyfly.data import Page", id="4-kernel-imports-pyfly-data"
    ),
    pytest.param(5, "baton_protocol/paths.py", "import httpx", id="5-protocol-imports-a-third-party-package"),
    pytest.param(6, "baton_cli/hook/answers.py", "import baton_sdk", id="6-hook-loads-the-sdk-at-start"),
    pytest.param(
        7, "baton_sdk/integrations/claude_agent_sdk.py", "import claude_agent_sdk", id="7-sdk-loads-a-host-sdk"
    ),
    pytest.param(8, "baton_server/app.py", "import uvloop", id="8-server-imports-uvloop"),
    pytest.param(
        9, "baton_server/identity/application/handlers.py", "import sqlalchemy", id="9-database-outside-persistence"
    ),
]


def _write_tree(base: Path, tree: dict[str, str]) -> None:
    for relative, text in tree.items():
        path = base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _lint_imports(tree_root: Path) -> subprocess.CompletedProcess[str]:
    lint_imports = shutil.which("lint-imports", path=str(Path(sys.executable).parent))
    assert lint_imports, "lint-imports is not installed in this environment"
    environment = {**os.environ, "PYTHONPATH": str(tree_root), "COLUMNS": "400", "NO_COLOR": "1"}
    return subprocess.run(
        [lint_imports, str(ROOT / "pyproject.toml"), "--no-cache"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _broken_rules(report: str) -> set[int]:
    """The numbers of the rules the summary reports as broken ("3. Contexts ... BROKEN (1 warning)")."""
    return {int(match[1]) for match in re.finditer(r"^(\d+)\. .* BROKEN\b", report, re.MULTILINE)}


def test_the_legal_tree_keeps_every_rule(tmp_path: Path) -> None:
    _write_tree(tmp_path, LEGAL_TREE)

    result = _lint_imports(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Contracts: 9 kept, 0 broken." in result.stdout


@pytest.mark.parametrize(("rule", "relative", "line"), VIOLATIONS)
def test_an_illegal_import_breaks_its_rule(tmp_path: Path, rule: int, relative: str, line: str) -> None:
    tree = dict(LEGAL_TREE)
    tree[relative] = tree[relative] + line + "\n"
    _write_tree(tmp_path, tree)

    result = _lint_imports(tmp_path)

    assert result.returncode == 1, result.stdout + result.stderr
    assert _broken_rules(result.stdout) == {rule}, result.stdout


def test_imports_inside_functions_and_type_checking_blocks_are_deferred() -> None:
    source = "\n".join(
        [
            "import os",  # 1: load time
            "from typing import TYPE_CHECKING",  # 2: load time
            "if TYPE_CHECKING:",
            "    import json",  # 4: type checking only
            "else:",
            "    import csv",  # 6: load time
            "try:",
            "    import tomllib",  # 8: load time
            "except ImportError:",
            "    pass",
            "class Settings:",
            "    import re",  # 12: a class body runs at load time
            "    def load(self):",
            "        import shutil",  # 14: inside a method
            "async def run():",
            "    from pathlib import Path",  # 16: inside a coroutine
            "if typing.TYPE_CHECKING:",
            "    import decimal",  # 18: type checking only
        ]
    )

    assert deferred_import_lines(source) == {4, 14, 16, 18}
