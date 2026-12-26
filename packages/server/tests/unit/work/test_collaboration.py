"""Comments with mentions, labels and search documents (R25.4, R25.7, D26, D32)."""

import datetime as dt
import uuid

import pytest

from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import Actor, Criterion, ItemType, WorkItem
from baton_server.work.domain.labels import Label, label_key
from baton_server.work.domain.search import comment_document, item_document

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def words(value: str, author: uuid.UUID = ANA) -> TextField:
    return TextField("text", value, author, text_id=uuid.uuid4())


def comment() -> Comment:
    created, _ = Comment.write(
        id=uuid.uuid4(),
        org_id=ORG,
        item_id=uuid.uuid4(),
        attribution=Attribution(ORG, TrustLevel.DEVICE_CLI, member_id=ANA),
        text=words("@ben can you check the totals?"),
        mentions=(BEN,),
        now=NOW,
    )
    return created


def test_a_comment_records_its_item_and_the_resolved_mentions() -> None:
    item_id = uuid.uuid4()
    _, events = Comment.write(
        id=uuid.uuid4(),
        org_id=ORG,
        item_id=item_id,
        attribution=Attribution(ORG, TrustLevel.DEVICE_CLI, member_id=ANA),
        text=words("@ben look"),
        mentions=(BEN,),
        now=NOW,
    )
    assert events[0].type == "comment.added"
    assert events[0].payload == {"item": str(item_id), "mentions": [str(BEN)]}


def test_a_comment_is_at_most_ten_thousand_characters() -> None:
    with pytest.raises(ValidationFailed):
        Comment.write(
            id=uuid.uuid4(),
            org_id=ORG,
            item_id=uuid.uuid4(),
            attribution=Attribution(ORG, TrustLevel.DEVICE_CLI, member_id=ANA),
            text=words("x" * 10_001),
            mentions=(),
            now=NOW,
        )


def test_only_the_author_edits_a_comment_against_its_version() -> None:
    note = comment()
    with pytest.raises(Forbidden):
        note.edit(words("mine now", BEN), editor_member_id=BEN, mentions=(), based_on=1, now=NOW)
    note.edit(words("@ben updated totals"), editor_member_id=ANA, mentions=(BEN,), based_on=1, now=NOW)
    assert (note.version, note.edited_at) == (2, NOW)
    with pytest.raises(StaleVersion):
        note.edit(words("again"), editor_member_id=ANA, mentions=(), based_on=1, now=NOW)


def test_the_author_or_a_maintainer_deletes_a_comment_once() -> None:
    note = comment()
    with pytest.raises(Forbidden):
        note.delete(by_member_id=BEN, maintainer=False, now=NOW)
    events = note.delete(by_member_id=BEN, maintainer=True, now=NOW)
    assert (note.deleted, events[0].type) == (True, "comment.deleted")
    with pytest.raises(TransitionNotAllowed):
        note.delete(by_member_id=ANA, maintainer=False, now=NOW)


def test_label_names_are_unique_without_regard_to_case() -> None:
    assert label_key(" Billing ") == label_key("billing")
    label, events = Label.create(id=uuid.uuid4(), org_id=ORG, name="Billing", color="#1a2b3c", now=NOW)
    assert (label.name, events[0].payload) == ("Billing", {"name": "Billing"})
    with pytest.raises(ValidationFailed):
        Label.create(id=uuid.uuid4(), org_id=ORG, name="x" * 51, color=None, now=NOW)
    with pytest.raises(ValidationFailed):
        Label.create(id=uuid.uuid4(), org_id=ORG, name="ok", color="red", now=NOW)


def test_an_item_document_holds_its_title_description_and_criteria() -> None:
    item, _ = WorkItem.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id="B-i1jk00abcdef",
        type=ItemType.BUG,
        project_id=PROJECT,
        initiative_id=None,
        title="Totals round wrong",
        actor=Actor(ANA, None, is_system=True),
        now=NOW,
        description={"symptom": TextField("symptom", "0.1 + 0.2 shows 0.30000000000000004", ANA)},
        criteria=[Criterion(TextField("criterion", "totals use decimals", ANA))],
    )
    document = item_document(item)
    assert (document.kind, document.record_id, document.project_id) == ("item", item.id, PROJECT)
    assert document.title == "B-i1jk00abcdef Totals round wrong"
    assert "0.30000000000000004" in document.body
    assert "totals use decimals" in document.body


def test_a_deleted_comment_leaves_no_searchable_text() -> None:
    note = comment()
    document = comment_document(note, PROJECT, "T-i1jk00abcdef")
    assert document is not None
    assert "totals" in document.body
    note.delete(by_member_id=ANA, maintainer=False, now=NOW)
    assert comment_document(note, PROJECT, "T-i1jk00abcdef") is None
