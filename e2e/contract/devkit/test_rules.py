"""The importer and the server redact secrets with the same rules (R32.10): a secret the importer missed would be
redacted by the server under another name, or not at all, if the two lists drifted apart."""

from __future__ import annotations

from baton_import import secrets as client
from baton_server.integration.devkit import secrets as server


def test_the_importer_and_the_server_share_one_rule_set() -> None:
    assert client.RULES == server.RULES
    assert client.GENERIC_MIN_ENTROPY == server.GENERIC_MIN_ENTROPY


def test_both_redact_the_same_text_the_same_way() -> None:
    text = "use " + "ghp_" + "k" * 36 + " and password = 'Zx9!Qm2#Lp7$Rt4%' and token-budget-default"
    assert client.Redactor().text(text) == server.Redactor().text(text)
    assert "[redacted:github-pat]" in server.Redactor().text(text)
