"""The live Codex launch passes the plugin's hooks through ``-c`` exactly: TOML reads back what the manifest says."""

from __future__ import annotations

import string
import tomllib
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from e2e.live.hosts import toml_value

bare_keys = st.text(alphabet=string.ascii_letters + string.digits + "_-", min_size=1, max_size=12)
scalars = st.one_of(st.text(), st.integers(min_value=-(2**63), max_value=2**63 - 1), st.booleans())
manifests = st.recursive(
    scalars, lambda inner: st.lists(inner, max_size=4) | st.dictionaries(bare_keys, inner, max_size=4), max_leaves=12
)


@given(manifests)
def test_toml_reads_back_every_manifest_value(value: Any) -> None:
    assert tomllib.loads(f"v = {toml_value(value)}")["v"] == value


def test_the_codex_hook_group_of_the_plugin_survives_the_conversion() -> None:
    group = [{"matcher": "^apply_patch$", "hooks": [{"type": "command", "command": "baton hook codex pre-tool"}]}]
    assert tomllib.loads(f"v = {toml_value(group)}")["v"] == group
