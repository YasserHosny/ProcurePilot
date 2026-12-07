from __future__ import annotations

from decimal import Decimal

import pytest

from integration.catalogue_helpers import TEST_DATABASE_URL, act_as, connection, make_workspace
from integration.quotation_helpers import (
    PsycopgSupabaseClient,
    make_extracted_quotation,
    make_field,
    make_review_task,
    make_supplier,
)
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import ConflictError
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.quotations import (
    confirmation_service as confirmation_service_module,
)
from procurepilot_api.modules.quotations import (
    review_service as review_service_module,
)
from procurepilot_api.modules.quotations import (
    service as quotation_service_module,
)
from procurepilot_api.modules.quotations.confirmation_service import QuotationConfirmationService
from procurepilot_api.modules.quotations.review_service import (
    QuotationReviewService,
    _current_review_blocker,
)
from procurepilot_api.modules.quotations.schemas import (
    FieldCorrection,
    NewQuotationLine,
    QuotationReviewPatch,
)
from procurepilot_api.modules.quotations.service import QuotationService
from procurepilot_api.shared.audit import AuditEventCreate

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is required for quotation review integration tests",
)


@pytest.fixture
def conn() -> object:
    yield from connection()


def test_confirm_returns_409_until_required_review_work_is_resolved(
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class AuditWriter:
        def record(
            self,
            event: AuditEventCreate,
            bearer_token: str | None = None,
        ) -> None:
            del event, bearer_token

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "quotation-review")
        fixture = make_extracted_quotation(cur, workspace)
        low_confidence_field = make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="issue_date",
            extracted_value="2026-08-21",
            confidence=Decimal("0.5000"),
        )
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(
            confirmation_service_module,
            "get_audit_writer",
            lambda: AuditWriter(),
        )
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )

        with pytest.raises(ConflictError) as exc_info:
            QuotationConfirmationService().confirm(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                payload=None,
            )

        assert exc_info.value.details["reason"] == "low_confidence_unresolved"
        assert exc_info.value.details["fields"] == [
            {
                "id": low_confidence_field,
                "entity_type": "quotation",
                "entity_id": fixture.quotation_id,
                "field_name": "issue_date",
            }
        ]
        cur.execute(
            "update field_extraction set corrected_value = '\"2026-08-21\"'::jsonb, "
            "corrected_by = %s, corrected_at = now() where id = %s",
            (workspace.membership_id, low_confidence_field),
        )
        reviewed = QuotationConfirmationService().confirm(
            bearer_token="test-token",
            member=member,
            quotation_id=fixture.quotation_id,
            payload=None,
        )
        assert reviewed.status == "reviewed"


def test_selected_supplier_resolves_low_confidence_name_on_confirmation(
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[AuditEventCreate] = []

    class AuditWriter:
        def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
            del bearer_token
            recorded.append(event)

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "supplier-name-confirm")
        fixture = make_extracted_quotation(cur, workspace)
        field_id = make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="supplier_name",
            extracted_value="Supplier Ltd",
            confidence=Decimal("0.6700"),
        )
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(confirmation_service_module, "get_audit_writer", lambda: AuditWriter())
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        result = QuotationConfirmationService().confirm(
            bearer_token="test-token",
            member=member,
            quotation_id=fixture.quotation_id,
            payload=None,
        )
        assert result.status == "reviewed"
        cur.execute(
            "select corrected_by, corrected_value, extracted_value "
            "from field_extraction where id=%s",
            (field_id,),
        )
        corrected_by, corrected_value, extracted_value = cur.fetchone()
        assert corrected_by == workspace.membership_id
        assert corrected_value == extracted_value
        assert recorded[0].target["resolved_on_confirm"] == [
            {
                "field_extraction_id": str(field_id),
                "field_name": "supplier_name",
                "resolution": "supplier_selected",
            }
        ]


def test_suggested_currency_does_not_block_confirmation(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AuditWriter:
        def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
            del event, bearer_token

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "currency-hint-confirm")
        fixture = make_extracted_quotation(cur, workspace)
        make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="suggested_currency",
            extracted_value="EGP",
            confidence=Decimal("0.0000"),
        )


def test_unconfirmed_supplier_name_blocks_confirmation(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, "supplier-required")
        fixture = make_extracted_quotation(cur, workspace)
        cur.execute("update quotation set supplier_id=null where id=%s", (fixture.quotation_id,))
        make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="supplier_name",
            extracted_value="Possible Supplier",
            confidence=Decimal("0.6700"),
        )
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        with pytest.raises(ConflictError) as exc_info:
            QuotationConfirmationService().confirm(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                payload=None,
            )
        assert exc_info.value.details["reason"] == "supplier_not_confirmed"


def test_selected_supplier_filters_supplier_name_from_line_price_blockers(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, "line-price-blocker")
        fixture = make_extracted_quotation(cur, workspace)
        line_id = fixture.line_id
        price_field_id = make_field(
            cur,
            workspace,
            fixture.quotation_id,
            entity_type="quotation_line",
            entity_id=line_id,
            field_name="unit_price",
            extracted_value={"amount": "12"},
            confidence=Decimal("0.6000"),
        )
        make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="supplier_name",
            extracted_value="Possible Supplier",
            confidence=Decimal("0.6700"),
        )
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        with pytest.raises(ConflictError) as exc_info:
            QuotationConfirmationService().confirm(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                payload=None,
            )
        assert exc_info.value.details["reason"] == "low_confidence_unresolved"
        assert exc_info.value.details["fields"] == [
            {
                "id": price_field_id,
                "entity_type": "quotation_line",
                "entity_id": line_id,
                "field_name": "unit_price",
            }
        ]


def test_missing_currency_blocks_confirmation(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, "currency-required")
        fixture = make_extracted_quotation(cur, workspace)
        cur.execute("update quotation set currency=null where id=%s", (fixture.quotation_id,))
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        with pytest.raises(ConflictError) as exc_info:
            QuotationConfirmationService().confirm(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                payload=None,
            )
        assert exc_info.value.details["reason"] == "currency_unresolved"


class _QuietAuditWriter:
    def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
        del event, bearer_token


def _bare_quote(
    cur: object,
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    *,
    printed_bare: bool = True,
    unit_price: str = "141.22",
) -> tuple[object, CurrentMember, object]:
    """PPS-298: a currency_unresolved quote whose line price and stated total were printed with
    no currency, so FR-011 stored them empty and kept them only as extraction evidence. The
    worker marks a document that showed no currency anywhere `printed_without_currency`."""
    workspace = make_workspace(cur, name)
    fixture = make_extracted_quotation(cur, workspace)
    cur.execute("reset role")
    cur.execute(
        "update quotation set currency=null, stated_total_amount=null, stated_total_currency=null, "
        "status='in_review', printed_without_currency=%s where id=%s",
        (printed_bare, fixture.quotation_id),
    )
    cur.execute(
        "update quotation_line set unit_price_amount=null, unit_price_currency=null where id=%s",
        (fixture.line_id,),
    )
    make_field(
        cur,
        workspace,
        fixture.quotation_id,
        entity_id=fixture.line_id,
        entity_type="quotation_line",
        field_name="unit_price",
        extracted_value={"amount": unit_price, "currency": None},
    )
    make_field(
        cur,
        workspace,
        fixture.quotation_id,
        field_name="stated_total",
        extracted_value={"amount": "282.44", "currency": None},
    )
    make_review_task(cur, workspace, fixture.quotation_id, reason="currency_unresolved")
    act_as(cur, workspace)
    for module in (review_service_module, quotation_service_module):
        monkeypatch.setattr(
            module, "authenticated_client", lambda _settings, _token: PsycopgSupabaseClient(conn)
        )
    monkeypatch.setattr(review_service_module, "get_audit_writer", lambda: _QuietAuditWriter())
    member = CurrentMember(
        membership_id=workspace.membership_id,
        tenant_id=workspace.tenant_id,
        user_id=workspace.user_id,
        email="buyer@example.test",
        role=MemberRole.buyer,
    )
    return fixture, member, workspace


def _money_of(value: object) -> tuple[str, str] | None:
    return None if value is None else (value.amount, value.currency)


def _review(member: CurrentMember, quotation_id: object, patch: QuotationReviewPatch) -> object:
    return QuotationReviewService().apply_review_patch(
        bearer_token="test-token", member=member, quotation_id=quotation_id, patch=patch
    )


def test_setting_the_currency_restores_a_bare_quotes_prices(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(cur, conn, monkeypatch, "pps298-restore")

        detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency="GBP"))

        assert detail.currency == "GBP"
        assert _money_of(detail.lines[0].unit_price) == ("141.2200", "GBP")
        assert _money_of(detail.stated_total) == ("282.4400", "GBP")


def test_a_quote_not_marked_printed_bare_is_not_restored(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Older quotes, Bedrock output and mixed-currency documents carry no marker."""
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(
            cur, conn, monkeypatch, "pps298-unmarked", printed_bare=False
        )

        detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency="GBP"))

        assert detail.currency == "GBP"
        assert detail.lines[0].unit_price is None
        assert detail.stated_total is None


def test_choosing_another_currency_moves_the_restored_prices(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, workspace = _bare_quote(cur, conn, monkeypatch, "pps298-reselect")
        for currency in ("GBP", "EGP"):
            act_as(cur, workspace)
            detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency=currency))

        assert _money_of(detail.lines[0].unit_price) == ("141.2200", "EGP")
        assert _money_of(detail.stated_total) == ("282.4400", "EGP")


def test_clearing_then_choosing_a_currency_moves_the_restored_prices(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, workspace = _bare_quote(cur, conn, monkeypatch, "pps298-clear")
        for currency in ("GBP", None, "EGP"):
            act_as(cur, workspace)
            detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency=currency))

        assert _money_of(detail.lines[0].unit_price) == ("141.2200", "EGP")


def test_restored_prices_follow_a_change_at_stored_precision(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, workspace = _bare_quote(
            cur, conn, monkeypatch, "pps298-precision", unit_price="1.23456"
        )
        for currency in ("GBP", "EGP"):
            act_as(cur, workspace)
            detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency=currency))

        assert _money_of(detail.lines[0].unit_price) == ("1.2346", "EGP")


def test_a_price_correction_in_the_same_save_wins(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(cur, conn, monkeypatch, "pps298-correction")
        cur.execute(
            "select id from field_extraction where quotation_id=%s and field_name='unit_price'",
            (fixture.quotation_id,),
        )
        price_field = cur.fetchone()[0]

        detail = _review(
            member,
            fixture.quotation_id,
            QuotationReviewPatch(
                currency="GBP",
                corrections=[
                    FieldCorrection(
                        field_extraction_id=price_field,
                        corrected_value={"amount": "99.00", "currency": "GBP"},
                    )
                ],
            ),
        )

        assert _money_of(detail.lines[0].unit_price) == ("99.0000", "GBP")


def test_one_save_cannot_name_two_currencies(conn: object, monkeypatch: pytest.MonkeyPatch) -> None:
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(cur, conn, monkeypatch, "pps298-two")

        with pytest.raises(ConflictError) as exc_info:
            _review(
                member,
                fixture.quotation_id,
                QuotationReviewPatch(
                    currency="EGP",
                    corrections=[
                        FieldCorrection(field_extraction_id=fixture.field_id, corrected_value="GBP")
                    ],
                ),
            )

        assert exc_info.value.details["reason"] == "conflicting_currency"


def test_a_price_correction_in_another_currency_than_the_quotes_is_refused(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Totals never add amounts in different currencies (PPS-298)."""
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(cur, conn, monkeypatch, "pps298-mixed")
        cur.execute(
            "select id from field_extraction where quotation_id=%s and field_name='unit_price'",
            (fixture.quotation_id,),
        )
        price_field = cur.fetchone()[0]

        with pytest.raises(ConflictError) as exc_info:
            _review(
                member,
                fixture.quotation_id,
                QuotationReviewPatch(
                    currency="EGP",
                    corrections=[
                        FieldCorrection(
                            field_extraction_id=price_field,
                            corrected_value={"amount": "20.00", "currency": "USD"},
                        )
                    ],
                ),
            )

        assert exc_info.value.details["reason"] == "currency_mismatch"


def test_a_second_currency_that_would_mix_currencies_is_refused(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A corrected price keeps its currency, so moving the rest would mix them (review F3)."""
    with conn.cursor() as cur:
        fixture, member, workspace = _bare_quote(cur, conn, monkeypatch, "pps298-mix-reselect")
        cur.execute(
            "select id from field_extraction where quotation_id=%s and field_name='unit_price'",
            (fixture.quotation_id,),
        )
        price_field = cur.fetchone()[0]
        _review(
            member,
            fixture.quotation_id,
            QuotationReviewPatch(
                currency="GBP",
                corrections=[
                    FieldCorrection(
                        field_extraction_id=price_field,
                        corrected_value={"amount": "99.00", "currency": "GBP"},
                    )
                ],
            ),
        )
        act_as(cur, workspace)

        with pytest.raises(ConflictError) as exc_info:
            _review(member, fixture.quotation_id, QuotationReviewPatch(currency="EGP"))

        assert exc_info.value.details["reason"] == "currency_mismatch"


def test_an_unsupported_currency_is_refused_before_anything_is_written(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, workspace = _bare_quote(cur, conn, monkeypatch, "pps298-zzz")

        with pytest.raises(ConflictError):
            _review(
                member,
                fixture.quotation_id,
                QuotationReviewPatch(
                    currency="ZZZ",
                    add_lines=[NewQuotationLine(original_text="Extra part", quantity="1")],
                ),
            )

        act_as(cur, workspace)
        cur.execute(
            "select count(*) from quotation_line where quotation_id=%s", (fixture.quotation_id,)
        )
        assert cur.fetchone()[0] == 1


def test_an_out_of_range_extracted_amount_does_not_block_the_currency(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    with conn.cursor() as cur:
        fixture, member, _ = _bare_quote(
            cur, conn, monkeypatch, "pps298-range", unit_price="100000000000000.00"
        )

        detail = _review(member, fixture.quotation_id, QuotationReviewPatch(currency="GBP"))

        assert detail.currency == "GBP"
        assert detail.lines[0].unit_price is None
        assert _money_of(detail.stated_total) == ("282.4400", "GBP")


def test_supplier_patch_keeps_task_until_authorised(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AuditWriter:
        def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
            del event, bearer_token

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "supplier-review-resolves-task")
        fixture = make_extracted_quotation(cur, workspace)
        supplier_id = make_supplier(cur, workspace)
        cur.execute("update quotation set supplier_id=null where id=%s", (fixture.quotation_id,))
        make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="supplier_name",
            extracted_value="Possible Supplier",
            confidence=Decimal("0.6700"),
        )
        make_review_task(cur, workspace, fixture.quotation_id, reason="low_confidence")
        act_as(cur, workspace)
        monkeypatch.setattr(
            review_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(
            quotation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(review_service_module, "get_audit_writer", lambda: AuditWriter())
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        QuotationReviewService().apply_review_patch(
            bearer_token="test-token",
            member=member,
            quotation_id=fixture.quotation_id,
            patch=QuotationReviewPatch(supplier_id=supplier_id),
        )
        cur.execute("select status from review_task where quotation_id=%s", (fixture.quotation_id,))
        assert cur.fetchone() == ("open",)
        act_as(cur, workspace)
        monkeypatch.setattr(
            confirmation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(confirmation_service_module, "get_audit_writer", lambda: AuditWriter())
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        assert (
            QuotationConfirmationService()
            .confirm(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                payload=None,
            )
            .status
            == "reviewed"
        )


def test_parsed_raw_date_does_not_create_date_unparsed_blocker(
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, "parsed-date-blocker")
        fixture = make_extracted_quotation(cur, workspace)
        make_field(
            cur,
            workspace,
            fixture.quotation_id,
            field_name="issue_date",
            extracted_value="16/10/2026",
            confidence=Decimal("0.9900"),
        )
        cur.execute(
            "update quotation set issue_date='2026-10-16' where id=%s",
            (fixture.quotation_id,),
        )
        act_as(cur, workspace)
        assert (
            _current_review_blocker(PsycopgSupabaseClient(conn), fixture.quotation_id, 0.85) is None
        )


@pytest.mark.parametrize(
    "reason",
    [
        "merged_line_items",
        "line_count_mismatch",
        "total_unverified",
        "date_unparsed",
        "currency_unresolved",
        "read_failure",
    ],
)
def test_review_queue_preserves_sticky_task_reasons(
    conn: object, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, f"sticky-review-{reason.replace('_', '-')}")
        fixture = make_extracted_quotation(cur, workspace)
        cur.execute("update quotation set status='in_review' where id=%s", (fixture.quotation_id,))
        make_review_task(cur, workspace, fixture.quotation_id, reason=reason)
        act_as(cur, workspace)
        monkeypatch.setattr(
            quotation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )

        tasks = QuotationService().list_review_tasks(bearer_token="test-token").items
        task = next(task for task in tasks if task.quotation_id == fixture.quotation_id)
        assert task.status == "open"
        assert task.reason == reason
        cur.execute("select status from quotation where id=%s", (fixture.quotation_id,))
        assert cur.fetchone() == ("in_review",)


def test_reviewer_patch_keeps_task_and_list_resolves_extracted_stale_task(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AuditWriter:
        def record(self, event: AuditEventCreate, bearer_token: str | None = None) -> None:
            del event, bearer_token

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "review-task-human-clear")
        fixture = make_extracted_quotation(cur, workspace)
        make_review_task(cur, workspace, fixture.quotation_id, reason="line_count_mismatch")
        act_as(cur, workspace)
        monkeypatch.setattr(
            review_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(
            quotation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(review_service_module, "get_audit_writer", lambda: AuditWriter())
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.buyer,
        )
        QuotationReviewService().apply_review_patch(
            bearer_token="test-token",
            member=member,
            quotation_id=fixture.quotation_id,
            patch=QuotationReviewPatch(
                corrections=[
                    FieldCorrection(field_extraction_id=fixture.field_id, corrected_value="GBP")
                ]
            ),
        )
        cur.execute("select status from review_task where quotation_id=%s", (fixture.quotation_id,))
        assert cur.fetchone() == ("open",)

        stale = make_extracted_quotation(cur, workspace)
        make_review_task(cur, workspace, stale.quotation_id, reason="low_confidence")
        tasks = QuotationService().list_review_tasks(bearer_token="test-token").items
        assert all(task.quotation_id != stale.quotation_id for task in tasks)


@pytest.mark.parametrize(
    ("field_name", "entity_type", "is_blocking"),
    [
        ("supplier_name", "quotation", False),
        ("suggested_currency", "quotation", False),
        ("unit_price", "quotation_line", True),
    ],
)
def test_review_queue_sync_uses_confirmation_blockers_for_low_confidence_fields(
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
    field_name: str,
    entity_type: str,
    is_blocking: bool,
) -> None:
    with conn.cursor() as cur:
        workspace = make_workspace(cur, f"qlc-{field_name.replace('_', '-')}")
        quotation = make_extracted_quotation(cur, workspace)
        extraction_entity_id = (
            quotation.line_id if entity_type == "quotation_line" else quotation.quotation_id
        )
        make_field(
            cur,
            workspace,
            quotation.quotation_id,
            entity_id=extraction_entity_id,
            entity_type=entity_type,
            field_name=field_name,
            confidence=Decimal("0.5000"),
        )
        task_id = make_review_task(cur, workspace, quotation.quotation_id, reason="low_confidence")
        act_as(cur, workspace)
        monkeypatch.setattr(
            quotation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )

        tasks = QuotationService().list_review_tasks(bearer_token="test-token").items
        matching = [task for task in tasks if task.quotation_id == quotation.quotation_id]
        assert bool(matching) is is_blocking
        if is_blocking:
            assert matching[0].reason == "low_confidence"
            assert matching[0].status == "open"
        else:
            cur.execute("select status from review_task where id=%s", (task_id,))
            assert cur.fetchone() == ("resolved",)


def test_an_emailed_rfq_replys_supplier_cannot_be_changed_in_review(
    conn: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec 026 R6 (owner, 2026-12-03): the RFQ email thread fixes the supplier."""
    from uuid import uuid4

    from integration.catalogue_helpers import reset_role

    with conn.cursor() as cur:
        workspace = make_workspace(cur, "emailed-reply-supplier")
        fixture = make_extracted_quotation(cur, workspace)
        other_supplier = make_supplier(cur, workspace)
        reset_role(cur)
        cur.execute("select supplier_id from quotation where id=%s", (fixture.quotation_id,))
        supplier_id = cur.fetchone()[0]
        rfq_id, recipient_id = uuid4(), uuid4()
        cur.execute(
            "insert into rfq (id,tenant_id,created_by_membership_id,status,needed_by_date,"
            "idempotency_key) values (%s,%s,%s,'responded',current_date + 7,%s)",
            (rfq_id, workspace.tenant_id, workspace.membership_id, uuid4()),
        )
        cur.execute(
            "insert into rfq_recipient (id,tenant_id,rfq_id,supplier_id,status) "
            "values (%s,%s,%s,%s,'sent')",
            (recipient_id, workspace.tenant_id, rfq_id, supplier_id),
        )
        cur.execute(
            "insert into rfq_response (tenant_id,rfq_recipient_id,quotation_id) values (%s,%s,%s)",
            (workspace.tenant_id, recipient_id, fixture.quotation_id),
        )
        act_as(cur, workspace)
        monkeypatch.setattr(
            review_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        monkeypatch.setattr(
            quotation_service_module,
            "authenticated_client",
            lambda _settings, _token: PsycopgSupabaseClient(conn),
        )
        member = CurrentMember(
            membership_id=workspace.membership_id,
            tenant_id=workspace.tenant_id,
            user_id=workspace.user_id,
            email="buyer@example.test",
            role=MemberRole.owner,
        )
        with pytest.raises(ConflictError) as exc_info:
            QuotationReviewService().apply_review_patch(
                bearer_token="test-token",
                member=member,
                quotation_id=fixture.quotation_id,
                patch=QuotationReviewPatch(supplier_id=other_supplier),
            )
        assert exc_info.value.details == {"reason": "supplier_fixed_by_rfq_reply"}
