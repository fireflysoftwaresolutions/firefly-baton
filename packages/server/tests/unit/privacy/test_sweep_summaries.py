"""The erasure sweep's rewrite of an erased person's name in inbox summaries (``spellings``, ``replaced`` and
``reworded``): each way a template wrote her name, whole or cut to fit its slot, becomes her pseudonym, and a name of
hers that stands inside another member's longer name stays."""

from __future__ import annotations

import pytest

from baton_server.privacy.adapters.persistence.sweep import replaced, reworded, spellings
from baton_server.shared.kernel.text import sanitize_inline

MARIA = "Maria Fernanda Gonzalez de la Vega Rodriguez y Alvarez-Montenegro"
LONG_DEVICE = "ThinkPad X1 Carbon Gen 11 of the field research team"
GONE = "former member 7"


@pytest.mark.parametrize("limit", [80, 60, 40, 20], ids=["whole", "cut to 60", "cut to 40", "cut to 20"])
def test_her_name_as_a_template_cut_it_becomes_the_pseudonym(limit: int) -> None:
    summary = f"baton: {sanitize_inline(MARIA, limit)} saved src/a.py inside your claim (seen by baton watch)"

    assert replaced(summary, spellings([MARIA]), GONE) == (
        f"baton: {GONE} saved src/a.py inside your claim (seen by baton watch)"
    )


@pytest.mark.parametrize(
    ("summary", "after"),
    [
        ("Ana Ruiz broke your claim on src/**", "Ana Ruiz broke your claim on src/**"),
        ("DOC-3 is no longer yours, changed by Ana Ruiz", "DOC-3 is no longer yours, changed by Ana Ruiz"),
        ("Ana took DOC-3 from Ana Ruiz", f"{GONE} took DOC-3 from Ana Ruiz"),
        ("Lucia Ana broke your claim on src/**", "Lucia Ana broke your claim on src/**"),
    ],
    ids=["his name starts with hers", "his name ends the summary", "her name and his", "another name ends with hers"],
)
def test_her_one_word_name_inside_another_members_longer_name_stays(summary: str, after: str) -> None:
    """Ana is erased while Ana Ruiz and Lucia Ana are other members: "Ana" is a whole word of their names too."""
    assert reworded(summary, ["Ana"], GONE, ["Ana Ruiz", "Lucia Ana", "Ben Okafor"]) == after


def test_another_members_name_counts_only_where_it_stands_whole() -> None:
    """Lea is erased while Lea Park is another member: "Lea Park" in "Lea Parkinson.md" is no one's name, so her name
    at its start is hers to rewrite."""
    summary = "Lea Parkinson.md changed by Lea"

    assert reworded(summary, ["Lea"], GONE, ["Lea Park"]) == f"{GONE} Parkinson.md changed by {GONE}"


def test_a_name_of_hers_another_member_has_whole_becomes_the_pseudonym() -> None:
    """Ana was Ana Ruiz before she renamed herself, and another member is Ana Ruiz now: a summary that words "Ana Ruiz"
    cannot say which of them it meant, and the erasure leaves no trace of hers."""
    summary = "Ana Ruiz broke your claim on src/**"

    assert reworded(summary, ["Ana", "Ana Ruiz"], GONE, ["Ana Ruiz"]) == f"{GONE} broke your claim on src/**"


DEVICES = {"Lea's MacBook Pro": "former device 1", "macOS device 2": "former device 2"}


@pytest.mark.parametrize(
    ("summary", "after"),
    [
        (
            "1 claim left Lea Park's handoff because Lea Park's device Lea's MacBook Pro was revoked: src/**",
            f"1 claim left {GONE}'s handoff because {GONE}'s device former device 1 was revoked: src/**",
        ),
        (
            "1 claim left Lea Park's handoff because the token of Lea Park's session on macOS device 2 was revoked",
            f"1 claim left {GONE}'s handoff because the token of {GONE}'s session on former device 2 was revoked",
        ),
        (
            f"5 claims left Lea Park's handoff because Lea Park's device {sanitize_inline(LONG_DEVICE, 20)} was lost",
            f"5 claims left {GONE}'s handoff because {GONE}'s device former device 3 was lost",
        ),
    ],
    ids=["a revoked device", "a revoked session's device", "a device name cut to 20"],
)
def test_her_device_named_after_her_name_becomes_its_pseudonym(summary: str, after: str) -> None:
    devices = {**DEVICES, LONG_DEVICE: "former device 3"}

    assert reworded(summary, ["Lea Park"], GONE, ["Ben Okafor"], devices) == after


def test_another_members_device_of_the_same_name_stays() -> None:
    """Ben's device has the generic name hers had: only a device named right after her name is hers."""
    summary = "1 claim left Ben Okafor's handoff because Ben Okafor's device macOS device 2 was revoked: src/**"

    assert reworded(summary, ["Lea Park"], GONE, ["Ben Okafor"], DEVICES) == summary


def test_a_device_after_another_members_longer_name_stays() -> None:
    """Ana is erased while Ana Ruiz is another member: Ana Ruiz's device keeps its name, though Ana had one so named."""
    summary = "1 claim left Ana Ruiz's handoff because Ana Ruiz's device macOS device 2 was revoked: src/**"

    assert reworded(summary, ["Ana"], GONE, ["Ana Ruiz"], DEVICES) == summary
