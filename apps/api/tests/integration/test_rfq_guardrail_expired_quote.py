"""PPS-300: the guardrail's evaluation flags an expired reply the way the Compare screen does, and
an expired reply never fires.

Uses PPS-148's two-reply fixture with the split hold off: reply 1 is the one the guardrail fires on.
Its landed costs then expire, as quotes past their validity date do.
"""

from __future__ import annotations

import os

import pytest

from integration.test_rfq_guardrail_split_hold import _connect, _rfq_with_a_cheaper_split, _snapshot
from integration.test_rfq_responses_landed_cost import _member
from procurepilot_api.config import get_settings
from procurepilot_api.modules.rfq.service import RfqService

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)


def _expire_reply(ids: dict, response_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "update landed_cost set valid_to = now() - interval '1 day' where quotation_line_id in"
            " (select ql.id from quotation_line ql join rfq_response r on r.quotation_id ="
            " ql.quotation_id where r.id = %s)",
            (ids[response_key],),
        )


def test_an_expired_reply_does_not_fire_and_responses_says_why() -> None:
    ids = _rfq_with_a_cheaper_split(threshold=None)
    before = _snapshot(ids)
    assert before is not None
    assert before.decisions[ids["guardrail_id"]].winning_response_id == ids["resp1_id"]

    _expire_reply(ids, "resp1_id")
    snapshot = _snapshot(ids)
    assert snapshot is not None
    expired = {c.rfq_response_id for c in snapshot.candidates if c.quote_expired}
    assert expired == {ids["resp1_id"]}
    decision = snapshot.decisions[ids["guardrail_id"]]
    # The next eligible reply fires (review F5: not merely "not reply 1").
    assert (decision.fired, decision.winning_response_id) == (True, ids["resp2_id"])

    responses = RfqService(get_settings()).list_responses(
        member=_member(ids["tenant_id"], ids["user_id"], ids["membership_id"]),
        rfq_id=ids["rfq_id"],
    )
    reply = next(r for r in responses.items if r.id == ids["resp1_id"])
    assert reply.quote_expired is True
    assert [e.reason for e in reply.guardrail_evaluations] == ["quote_expired"]


def test_a_valid_reply_is_not_flagged() -> None:
    ids = _rfq_with_a_cheaper_split(threshold=None)
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert not any(c.quote_expired for c in snapshot.candidates)


def test_a_fallback_priced_in_two_currencies_is_not_promoted() -> None:
    """Review F2: once the cheapest reply expires, a reply whose prepared prices span two currencies
    must not win, since preparation refuses it (mixed_currencies)."""
    ids = _rfq_with_a_cheaper_split(threshold=None)
    _expire_reply(ids, "resp1_id")
    with _connect() as conn:
        # Every money column of one line's landed cost in EUR (no-conversion check), the reply's
        # other line still GBP.
        columns = [
            row[0]
            for row in conn.execute(
                "select column_name from information_schema.columns where table_name ="
                " 'landed_cost' and column_name like '%%\\_currency'"
            ).fetchall()
        ]
        conn.execute(
            "update landed_cost set "
            + ", ".join(f"{c} = 'EUR'" for c in columns)  # noqa: S608
            + " where quotation_line_id = %s",
            (ids["ql2_b"],),
        )
    snapshot = _snapshot(ids)
    assert snapshot is not None
    assert snapshot.decisions[ids["guardrail_id"]].fired is False
    reply2 = next(c for c in snapshot.candidates if c.rfq_response_id == ids["resp2_id"])
    assert reply2.currency == "mixed"
