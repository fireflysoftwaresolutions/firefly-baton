"""The holder session's notice the watch writes (D446) is a kind the session's notices accept and the contract's
``Notice.kind`` lists, so the holder's next answer can carry it."""

import datetime as dt
import uuid
from pathlib import Path

import yaml

from baton_server.execution.domain.work import Notice
from baton_server.integration.watch.gateways import NOTICE_KIND

CONTRACT = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"


def test_the_watch_notice_kind_is_a_session_notice_the_contract_lists() -> None:
    notice = Notice(
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        NOTICE_KIND,
        "baton: Ben Ito saved pricing/eu.xlsx inside your claim (seen by baton watch)",
        dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC),
    )
    assert notice.kind == "conflict_observed"
    kinds = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["Notice"]["properties"][
        "kind"
    ]
    assert NOTICE_KIND in kinds["enum"]
