from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

import psycopg.errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from procurepilot_api.config import Settings, get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    ConflictError,
    NotFoundError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.offers.service import _authenticated_db
from procurepilot_api.modules.savings.baseline import (
    CALCULATION_VERSION,
    MONEY_QUANT,
    PO_BASELINE_STATUSES,
    QUANTITY_QUANT,
    BaselineCapture,
    capture_baseline,
)
from procurepilot_api.modules.savings.schemas import (
    DeliveryResult,
    Money,
    PurchaseOutcomeCreate,
    PurchaseOutcomeCreated,
    PurchaseOutcomePrefill,
    PurchaseOutcomePrefillLine,
    PurchaseRecord,
    SavingList,
    SavingRecord,
)

LOGGER = logging.getLogger(__name__)
MAX_RECORDABLE_QUANTITY = Decimal("1000000000000")


class SavingsService:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def record_purchase(
        self,
        *,
        member: CurrentMember,
        payload: PurchaseOutcomeCreate,
        idempotency_key: UUID | None = None,
    ) -> tuple[PurchaseOutcomeCreated, bool]:
        if payload.unit_price.currency != payload.total_paid.currency:
            raise UnprocessableEntityError(details={"currency": "unit_price_total_paid_mismatch"})
        if payload.corrects_saving_id is not None and payload.purchase_order_line_id is None:
            raise UnprocessableEntityError(
                details={"corrects_saving_id": "requires_purchase_order_line_id"}
            )
        with _authenticated_db(self._settings, member) as conn, _as_ledger_app(conn):
            # A retry answers with what was recorded, even if the order has moved on since.
            replay = _replay(conn, member.tenant_id, idempotency_key)
            if replay is not None:
                return _same_outcome(replay, payload), False
            _visible(
                conn,
                "workspace_product",
                payload.workspace_product_id,
                # An order line's own product may have been archived since the order was placed.
                extra="status = 'active'" if payload.purchase_order_line_id is None else None,
            )
            _visible_optional(conn, "supplier", payload.supplier_id)
            _visible_optional(conn, "quotation_line", payload.quotation_line_id)
            _visible_optional(conn, "match_decision", payload.match_decision_id)
            _visible_optional(conn, "landed_cost", payload.landed_cost_id)
            supplier_id = payload.supplier_id
            source_order_id: UUID | None = None
            reversed_saving_id: UUID | None = None
            ordered_at = payload.ordered_at
            if payload.purchase_order_line_id is not None:
                order_line = _recordable_order_line(conn, payload.purchase_order_line_id)
                if order_line["workspace_product_id"] != payload.workspace_product_id:
                    raise UnprocessableEntityError(
                        details={"purchase_order_line_id": "product_mismatch"}
                    )
                if str(order_line["base_unit"]) != payload.base_unit:
                    raise UnprocessableEntityError(
                        details={"purchase_order_line_id": "base_unit_mismatch"}
                    )
                if supplier_id is None:
                    supplier_id = order_line["supplier_id"]
                elif supplier_id != order_line["supplier_id"]:
                    raise UnprocessableEntityError(
                        details={"purchase_order_line_id": "supplier_mismatch"}
                    )
                source_order_id = order_line["purchase_order_id"]
                # Dated by the order, as an automatic record is, whatever time zone the client
                # sent its date in: bill matching compares calendar dates. A delivery in the first
                # hours of the order date in a zone ahead of UTC is still not before the order.
                ordered_at = order_line["ordered_at"]
                delivered_at = payload.delivered_at
                if delivered_at is not None and delivered_at.tzinfo is None:
                    delivered_at = delivered_at.replace(tzinfo=UTC)  # as the database reads it
                if delivered_at is not None and delivered_at < ordered_at:
                    ordered_at = delivered_at
                if payload.corrects_saving_id is not None:
                    reversed_saving_id = _reverse_automatic_saving_for_correction(
                        conn,
                        tenant_id=member.tenant_id,
                        reversed_by=member.membership_id,
                        purchase_order_id=source_order_id,
                        purchase_order_line_id=payload.purchase_order_line_id,
                        saving_id=payload.corrects_saving_id,
                    )
                    if reversed_saving_id is None:
                        # The same correction, committed by a concurrent retry while this waited.
                        replay = _replay(conn, member.tenant_id, idempotency_key)
                        if replay is not None:
                            return _same_outcome(replay, payload), False
                        raise ConflictError(details={"reason": "saving_changed"})
            baseline = capture_baseline(
                conn,
                product_id=payload.workspace_product_id,
                quantity=payload.quantity,
                actual=payload.total_paid,
                base_unit=payload.base_unit,
                exclude_purchase_order_id=source_order_id,
            )
            try:
                purchase, saving = _insert_purchase_and_saving(
                    conn,
                    tenant_id=member.tenant_id,
                    recorded_by=member.membership_id,
                    workspace_product_id=payload.workspace_product_id,
                    supplier_id=supplier_id,
                    quotation_line_id=payload.quotation_line_id,
                    match_decision_id=payload.match_decision_id,
                    landed_cost_id=payload.landed_cost_id,
                    purchase_order_line_id=payload.purchase_order_line_id,
                    quantity=payload.quantity,
                    base_unit=payload.base_unit,
                    unit_price=payload.unit_price,
                    total_paid=payload.total_paid,
                    delivery_result=payload.delivery_result,
                    ordered_at=ordered_at,
                    delivered_at=payload.delivered_at,
                    notes=payload.notes,
                    idempotency_key=idempotency_key,
                    baseline=baseline,
                )
            except psycopg.errors.UniqueViolation as exc:
                conn.rollback()
                replay = _replay(conn, member.tenant_id, idempotency_key)
                if replay is None:
                    if exc.diag.constraint_name == "purchase_record_purchase_order_line_key":
                        raise ConflictError(
                            details={"reason": "purchase_order_line_already_recorded"}
                        ) from exc
                    raise
                return _same_outcome(replay, payload), False
            if reversed_saving_id is not None:
                _audit(conn, member, "savings.saving_corrected", source_order_id)
            return (
                PurchaseOutcomeCreated(
                    purchase_record=_purchase(purchase),
                    saving_record=_saving(saving),
                    reversed_saving_id=reversed_saving_id,
                ),
                True,
            )

    def purchase_prefill(
        self, *, member: CurrentMember, purchase_order_id: UUID
    ) -> PurchaseOutcomePrefill:
        """One outcome line per PO line, converted from packs to base units (ADR-020)."""
        with _authenticated_db(self._settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "select id, order_number, status::text as status, supplier_id, order_date "
                    "from purchase_order where id = %s",
                    (purchase_order_id,),
                )
                order = cur.fetchone()
                if order is None:
                    raise NotFoundError(details={"resource": "purchase_order"})
                order = dict(order)
                if order["status"] not in PO_BASELINE_STATUSES:
                    raise ConflictError(details={"reason": "purchase_order_not_recordable"})
                cur.execute(
                    """
                    select pol.id, pol.line_number, pol.description, pol.workspace_product_id,
                           pol.ordered_quantity, pol.base_unit, pol.unit_price_amount,
                           pol.unit_price_currency, pol.pack_base_quantity,
                           pol.tax_amount, pol.tax_currency,
                           recorded.saving_id, recorded.saving_status, recorded.recording_source
                    from purchase_order_line pol
                    left join lateral (
                      select sr.id as saving_id, sr.status::text as saving_status,
                             pr.recording_source
                      from purchase_record pr
                      join current_saving_record sr on sr.purchase_record_id = pr.id
                      where pr.purchase_order_line_id = pol.id
                      limit 1
                    ) recorded on true
                    where pol.purchase_order_id = %s
                    order by pol.line_number
                    """,
                    (purchase_order_id,),
                )
                rows = [dict(row) for row in cur.fetchall()]
        return PurchaseOutcomePrefill(
            purchase_order_id=UUID(str(order["id"])),
            order_number=str(order["order_number"]),
            status=str(order["status"]),
            supplier_id=UUID(str(order["supplier_id"])),
            order_date=order["order_date"],
            delivery_result=_delivery_result(str(order["status"])),
            lines=[_prefill_line(row) for row in rows],
        )

    def list_savings(
        self,
        *,
        member: CurrentMember,
        status: str | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        supplier_id: UUID | None = None,
        branch_id: UUID | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SavingList:
        if branch_id is not None:
            raise UnprocessableEntityError(details={"branch_id": "unsupported_in_phase_1"})
        capped = max(1, min(limit, 100))
        offset = _decode_cursor(cursor)
        clauses = []
        params: dict[str, object] = {"limit": capped + 1, "offset": offset}
        if status is not None:
            clauses.append("status = %(status)s")
            params["status"] = status
        if period_start is not None:
            clauses.append("recorded_at::date >= %(period_start)s")
            params["period_start"] = period_start
        if period_end is not None:
            clauses.append("recorded_at::date <= %(period_end)s")
            params["period_end"] = period_end
        if supplier_id is not None:
            clauses.append("supplier_id = %(supplier_id)s")
            params["supplier_id"] = supplier_id
        where = "" if not clauses else "where " + " and ".join(clauses)
        with _authenticated_db(self._settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"""
                    select *
                    from current_saving_record {where}
                    order by recorded_at desc, id desc
                    limit %(limit)s offset %(offset)s
                    """,
                    params,
                )
                rows = [dict(row) for row in cur.fetchall()]
        next_cursor = _encode_cursor(offset + capped) if len(rows) > capped else None
        return SavingList(items=[_saving(row) for row in rows[:capped]], next_cursor=next_cursor)

    def get_saving(self, *, member: CurrentMember, saving_id: UUID) -> SavingRecord:
        with _authenticated_db(self._settings, member) as conn:
            row = _saving_row(conn, saving_id)
        return _saving(row)

    def verify_saving(self, *, member: CurrentMember, saving_id: UUID) -> SavingRecord:
        with _authenticated_db(self._settings, member) as conn, _as_ledger_app(conn):
            existing = _saving_row(conn, saving_id)
            if existing["status"] == "verified":
                raise ConflictError(details={"reason": "saving_already_verified"})
            # The row lock a withdraw or cancel takes first (lock_order_savings); decide after it.
            # Only a pending saving can be locked for update, so none means another request
            # verified it meanwhile.
            if not _lock_pending_saving(conn, saving_id):
                raise ConflictError(details={"reason": "saving_already_verified"})
            if not _is_current(conn, saving_id):
                raise ConflictError(details={"reason": "saving_reversed"})
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    update saving_record
                    set status = 'verified', verified_at = now(), verified_by = %s
                    where id = %s and status = 'pending'
                    returning *
                    """,
                    (member.membership_id, saving_id),
                )
                row = cur.fetchone()
        if row is None:
            raise ConflictError(details={"reason": "saving_not_verifiable"})
        return _saving(dict(row))


def get_savings_service() -> SavingsService:
    return SavingsService()


@contextmanager
def _as_ledger_app(conn: object) -> Iterator[None]:
    """Act as the API's own role (PPS-252), then return to `authenticated`.

    Writes, and the row locks taken before them (FOR UPDATE / FOR SHARE need the UPDATE
    privilege), run as `ledger_app`; the role is put back so the connection doesn't stay in it.
    """
    conn.execute("set local role ledger_app")
    yield
    # Only on success: after a failed statement the transaction is aborted, so the reset would
    # raise and hide the original error. The rollback that follows clears the local role anyway.
    conn.execute("set local role authenticated")


def record_submitted_order(
    conn: object, *, tenant_id: UUID, recorded_by: UUID, purchase_order_id: UUID
) -> int:
    """Record a pending saving for each recordable line of a just-submitted order (ADR-029).

    Runs inside the submit transaction. Each line gets the figures «Record outcome» would prefill,
    so an automatic saving and a manual one for the same line are computed the same way.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select pol.id, pol.line_number, pol.description, pol.workspace_product_id,
                   pol.ordered_quantity, pol.base_unit, pol.unit_price_amount,
                   pol.unit_price_currency, pol.pack_base_quantity,
                   pol.tax_amount, pol.tax_currency, po.supplier_id,
                   (po.order_date::timestamp at time zone 'UTC') as ordered_at,
                   prl.estimated_unit_price_source_landed_cost_id as landed_cost_id,
                   null::uuid as saving_id
            from purchase_order_line pol
            join purchase_order po
              on po.tenant_id = pol.tenant_id and po.id = pol.purchase_order_id
            left join purchase_request_line prl
              on prl.tenant_id = pol.tenant_id and prl.id = pol.source_request_line_id
            where pol.tenant_id = %s and pol.purchase_order_id = %s
            order by pol.line_number
            """,
            (tenant_id, purchase_order_id),
        )
        rows = [dict(row) for row in cur.fetchall()]
    recorded = 0
    for row in rows:
        line = _prefill_line(row)
        if not line.recordable or line.workspace_product_id is None:
            continue
        baseline = capture_baseline(
            conn,
            product_id=line.workspace_product_id,
            quantity=line.quantity,
            actual=line.total_paid,
            base_unit=line.base_unit,
            exclude_purchase_order_id=purchase_order_id,
        )
        try:
            # A savepoint per line: a figure the ledger's columns can't hold (an extreme baseline
            # from a tiny earlier pack) skips that line's saving instead of failing the submit.
            with conn.transaction():
                _insert_purchase_and_saving(
                    conn,
                    tenant_id=tenant_id,
                    recorded_by=recorded_by,
                    workspace_product_id=line.workspace_product_id,
                    supplier_id=_uuid_or_none(row["supplier_id"]),
                    quotation_line_id=None,
                    match_decision_id=None,
                    # The compared offer the request was priced from: evidence, and the
                    # branch a report attributes the saving to.
                    landed_cost_id=_uuid_or_none(row["landed_cost_id"]),
                    purchase_order_line_id=line.purchase_order_line_id,
                    quantity=line.quantity,
                    base_unit=line.base_unit,
                    unit_price=line.unit_price,
                    total_paid=line.total_paid,
                    delivery_result="ordered",
                    ordered_at=row["ordered_at"],
                    delivered_at=None,
                    notes=None,
                    idempotency_key=None,
                    baseline=baseline,
                    recording_source="order_submitted",
                )
        except psycopg.errors.NumericValueOutOfRange:
            LOGGER.warning(
                "automatic saving skipped: a figure is out of range",
                extra={"purchase_order_line_id": str(line.purchase_order_line_id)},
            )
            continue
        recorded += 1
    return recorded


def lock_order_savings(cur: object, *, tenant_id: UUID, purchase_order_id: UUID) -> None:
    """Lock the current savings recorded from an order's lines (ADR-029).

    Withdraw and cancel take these locks before deciding anything, and verification takes the same
    row lock, so a saving can't be verified and reversed by two transactions at once.
    """
    cur.execute(
        """
        select sr.id
        from saving_record sr
        join purchase_record pr
          on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
        join purchase_order_line pol
          on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
        where pol.tenant_id = %(tenant_id)s and pol.purchase_order_id = %(order_id)s
          and not exists (
            select 1 from saving_reversal rv
            where rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
          )
        order by sr.id
        for update of sr
        """,
        {"tenant_id": tenant_id, "order_id": purchase_order_id},
    )


def savings_reversed_in_transaction(
    cur: object, *, tenant_id: UUID, purchase_order_id: UUID
) -> int:
    """How many of the order's savings this transaction reversed.

    The reversal itself is written by the purchase_order_reverses_savings trigger when the order is
    cancelled or withdrawn (ADR-029); a reversal's ``reversed_at`` defaults to the transaction time.
    """
    cur.execute(
        "select count(*) as reversed from saving_reversal "
        "where tenant_id = %s and purchase_order_id = %s and reversed_at = now()",
        (tenant_id, purchase_order_id),
    )
    row = cur.fetchone()
    return int(row["reversed"] if isinstance(row, dict) else row[0])


def _reverse_automatic_saving_for_correction(
    conn: object,
    *,
    tenant_id: UUID,
    reversed_by: UUID,
    purchase_order_id: UUID,
    purchase_order_line_id: UUID,
    saving_id: UUID,
) -> UUID | None:
    """Reverse `saving_id`, the line's automatic pending saving, so the outcome replaces it.

    PPS-250. Takes the row lock that verification, withdraw and cancel take (lock_order_savings)
    before deciding. Returns None, reversing nothing, when the line's current automatic pending
    saving is no longer `saving_id`: verified, reversed or replaced (a withdrawn and resubmitted
    order) since the form was filled.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select sr.id
            from saving_record sr
            join purchase_record pr
              on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
            where pr.tenant_id = %(tenant_id)s and pr.purchase_order_line_id = %(line_id)s
              and pr.recording_source = 'order_submitted' and sr.status = 'pending'
              and not exists (
                select 1 from saving_reversal rv
                where rv.tenant_id = sr.tenant_id and rv.saving_record_id = sr.id
              )
            order by sr.id
            for update of sr
            """,
            {"tenant_id": tenant_id, "line_id": purchase_order_line_id},
        )
        row = cur.fetchone()
        if row is None or UUID(str(row[0])) != saving_id:
            return None
        # Decided after the lock: a reversal committed while this waited is visible only now.
        if not _is_current(conn, saving_id):
            return None
        cur.execute(
            "insert into saving_reversal "
            "(tenant_id, saving_record_id, purchase_order_id, reason, reversed_by) "
            "values (%s, %s, %s, 'corrected', %s)",
            (tenant_id, saving_id, purchase_order_id, reversed_by),
        )
    return UUID(str(saving_id))


def _replay(
    conn: object, tenant_id: UUID, idempotency_key: UUID | None
) -> PurchaseOutcomeCreated | None:
    """The outcome an earlier request with this Idempotency-Key recorded, if any."""
    if idempotency_key is None:
        return None
    with conn.cursor(row_factory=dict_row) as lookup:
        lookup.execute(
            "select * from purchase_record where tenant_id = %s and idempotency_key = %s",
            (tenant_id, idempotency_key),
        )
        purchase = lookup.fetchone()
        if purchase is None:
            return None
        purchase = dict(purchase)
        lookup.execute(
            "select * from saving_record where tenant_id = %s and purchase_record_id = %s",
            (tenant_id, purchase["id"]),
        )
        saving = dict(lookup.fetchone())
    return PurchaseOutcomeCreated(
        purchase_record=_purchase(purchase),
        saving_record=_saving(saving),
        reversed_saving_id=_corrected_saving_id(conn, purchase),
        saving_current=_is_current(conn, UUID(str(saving["id"]))),
    )


def _same_outcome(
    replay: PurchaseOutcomeCreated, payload: PurchaseOutcomeCreate
) -> PurchaseOutcomeCreated:
    """`replay` if it is the outcome `payload` asks for: same order line, same corrected saving.

    A key reused for another outcome answers nothing (409 idempotency_key_reused).
    """
    if (
        replay.purchase_record.purchase_order_line_id != payload.purchase_order_line_id
        or replay.reversed_saving_id != payload.corrects_saving_id
    ):
        raise ConflictError(details={"reason": "idempotency_key_reused"})
    return replay


def _corrected_saving_id(conn: object, purchase: dict[str, object]) -> UUID | None:
    """The automatic saving a replayed outcome corrected, if it corrected one.

    A line is corrected at most once: the manual saving that replaces the automatic one blocks a
    withdraw, so no later automatic saving can follow it.
    """
    if purchase.get("purchase_order_line_id") is None:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """
            select rv.saving_record_id
            from saving_reversal rv
            join saving_record sr
              on sr.tenant_id = rv.tenant_id and sr.id = rv.saving_record_id
            join purchase_record pr
              on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
            where pr.tenant_id = %s and pr.purchase_order_line_id = %s
              and rv.reason = 'corrected'
            """,
            (purchase["tenant_id"], purchase["purchase_order_line_id"]),
        )
        row = cur.fetchone()
    return None if row is None else UUID(str(row[0]))


def _audit(conn: object, member: CurrentMember, action: str, identifier: UUID) -> None:
    """Append an audit event in the recording's own transaction."""
    conn.execute(
        "select record_audit_event(%s, %s::audit_outcome, %s, %s, %s, %s::jsonb, null)",
        (
            action,
            "success",
            member.tenant_id,
            member.membership_id,
            member.email,
            json.dumps({"id": str(identifier)}),
        ),
    )


def _insert_purchase_and_saving(
    conn: object,
    *,
    tenant_id: UUID,
    recorded_by: UUID,
    workspace_product_id: UUID,
    supplier_id: UUID | None,
    quotation_line_id: UUID | None,
    match_decision_id: UUID | None,
    landed_cost_id: UUID | None,
    purchase_order_line_id: UUID | None,
    quantity: Decimal,
    base_unit: str,
    unit_price: Money,
    total_paid: Money,
    delivery_result: str,
    ordered_at: object,
    delivered_at: object,
    notes: str | None,
    idempotency_key: UUID | None,
    baseline: BaselineCapture,
    recording_source: str = "manual",
) -> tuple[dict[str, object], dict[str, object]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            insert into purchase_record (
              tenant_id, workspace_product_id, supplier_id, quotation_line_id,
              match_decision_id, landed_cost_id, purchase_order_line_id, recorded_by,
              quantity, base_unit,
              unit_price_amount, unit_price_currency, total_paid_amount,
              total_paid_currency, delivery_result, ordered_at, delivered_at, notes,
              idempotency_key, recording_source
            ) values (
              %(tenant_id)s, %(workspace_product_id)s, %(supplier_id)s,
              %(quotation_line_id)s, %(match_decision_id)s, %(landed_cost_id)s,
              %(purchase_order_line_id)s, %(recorded_by)s, %(quantity)s, %(base_unit)s,
              %(unit_price_amount)s,
              %(unit_price_currency)s, %(total_paid_amount)s, %(total_paid_currency)s,
              %(delivery_result)s, %(ordered_at)s, %(delivered_at)s, %(notes)s,
              %(idempotency_key)s, %(recording_source)s
            )
            returning *
            """,
            {
                "recording_source": recording_source,
                "tenant_id": tenant_id,
                "workspace_product_id": workspace_product_id,
                "supplier_id": supplier_id,
                "quotation_line_id": quotation_line_id,
                "match_decision_id": match_decision_id,
                "landed_cost_id": landed_cost_id,
                "purchase_order_line_id": purchase_order_line_id,
                "recorded_by": recorded_by,
                "quantity": quantity,
                "base_unit": base_unit,
                "unit_price_amount": unit_price.amount,
                "unit_price_currency": unit_price.currency,
                "total_paid_amount": total_paid.amount,
                "total_paid_currency": total_paid.currency,
                "delivery_result": delivery_result,
                "ordered_at": ordered_at,
                "delivered_at": delivered_at,
                "notes": notes,
                "idempotency_key": idempotency_key,
            },
        )
        purchase = dict(cur.fetchone())
        cur.execute(
            """
            insert into saving_record (
              tenant_id, purchase_record_id, workspace_product_id, supplier_id,
              status, baseline_policy, baseline_source_landed_cost_ids,
              baseline_source_po_line_ids, baseline_unit_price_amount,
              baseline_unit_price_currency,
              baseline_value_amount, baseline_value_currency, actual_value_amount,
              actual_value_currency, delta_amount, delta_currency, calculation_version,
              calculation_inputs, recorded_by
            ) values (
              %(tenant_id)s, %(purchase_record_id)s, %(workspace_product_id)s,
              %(supplier_id)s, 'pending', %(baseline_policy)s,
              %(baseline_source_landed_cost_ids)s, %(baseline_source_po_line_ids)s,
              %(baseline_unit_price_amount)s,
              %(baseline_unit_price_currency)s, %(baseline_value_amount)s,
              %(baseline_value_currency)s, %(actual_value_amount)s,
              %(actual_value_currency)s, %(delta_amount)s, %(delta_currency)s,
              %(calculation_version)s, %(calculation_inputs)s, %(recorded_by)s
            )
            returning *
            """,
            {
                "tenant_id": tenant_id,
                "purchase_record_id": purchase["id"],
                "workspace_product_id": workspace_product_id,
                "supplier_id": supplier_id,
                "baseline_policy": baseline.policy,
                "baseline_source_landed_cost_ids": baseline.source_landed_cost_ids,
                "baseline_source_po_line_ids": baseline.source_po_line_ids,
                "baseline_unit_price_amount": (
                    None if baseline.unit_price is None else baseline.unit_price.amount
                ),
                "baseline_unit_price_currency": (
                    None if baseline.unit_price is None else baseline.unit_price.currency
                ),
                "baseline_value_amount": None if baseline.value is None else baseline.value.amount,
                "baseline_value_currency": (
                    None if baseline.value is None else baseline.value.currency
                ),
                "actual_value_amount": total_paid.amount,
                "actual_value_currency": total_paid.currency,
                "delta_amount": None if baseline.delta is None else baseline.delta.amount,
                "delta_currency": None if baseline.delta is None else baseline.delta.currency,
                "calculation_version": CALCULATION_VERSION,
                "calculation_inputs": Jsonb(baseline.calculation_inputs),
                "recorded_by": recorded_by,
            },
        )
        saving = dict(cur.fetchone())
    return purchase, saving


def _recordable_order_line(conn: object, line_id: UUID) -> dict[str, object]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select pol.id, pol.purchase_order_id, pol.workspace_product_id, pol.base_unit,
                   po.supplier_id, po.status::text as status,
                   (po.order_date::timestamp at time zone 'UTC') as ordered_at
            from purchase_order_line pol
            join purchase_order po
              on po.tenant_id = pol.tenant_id and po.id = pol.purchase_order_id
            where pol.id = %s
            -- Held to commit: a cancel or withdraw (FOR UPDATE on the header) waits, or wins first
            -- and this then sees the new status.
            for share of po
            """,
            (line_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "purchase_order_line"})
    row = dict(row)
    if row["status"] not in PO_BASELINE_STATUSES:
        raise ConflictError(details={"reason": "purchase_order_not_recordable"})
    return row


def _delivery_result(order_status: str) -> DeliveryResult:
    if order_status in {"received", "closed"}:
        return "delivered"
    if order_status == "partially_received":
        return "partially_delivered"
    return "ordered"


def _prefill_line(row: dict[str, object]) -> PurchaseOutcomePrefillLine:
    packs = Decimal(str(row["ordered_quantity"]))
    pack_size = row.get("pack_base_quantity")
    per_pack = Decimal("1") if pack_size is None else Decimal(str(pack_size))
    currency = str(row["unit_price_currency"])
    pack_price = Decimal(str(row["unit_price_amount"]))
    quantity = (packs * per_pack).quantize(QUANTITY_QUANT, rounding=ROUND_HALF_UP)
    recorded = row.get("saving_id") is not None
    # An automatic saving still pending is corrected by recording the line (PPS-250).
    correction = (
        recorded
        and row.get("recording_source") == "order_submitted"
        and row.get("saving_status") == "pending"
    )
    reason = None
    if recorded and not correction:
        reason = "already_recorded"
    elif row.get("workspace_product_id") is None:
        reason = "no_product"
    elif quantity <= 0:
        reason = "zero_quantity"
    elif quantity >= MAX_RECORDABLE_QUANTITY:
        # purchase_record.quantity is numeric(18, 6); the order line allows more packs than that
        # many base units.
        reason = "quantity_out_of_range"
    return PurchaseOutcomePrefillLine(
        purchase_order_line_id=UUID(str(row["id"])),
        line_number=int(row["line_number"]),
        description=str(row["description"]),
        workspace_product_id=_uuid_or_none(row.get("workspace_product_id")),
        ordered_packs=packs,
        pack_base_quantity=None if pack_size is None else per_pack,
        quantity=quantity,
        base_unit=str(row["base_unit"]),
        unit_price=Money(
            amount=(pack_price / per_pack).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP),
            currency=currency,
        ),
        # Exclusive of tax, like the baseline's unit prices.
        total_paid=Money(
            amount=(pack_price * packs).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP),
            currency=currency,
        ),
        tax=Money(amount=Decimal(str(row["tax_amount"])), currency=str(row["tax_currency"])),
        recordable=reason is None,
        reason=reason,
        recorded_saving_id=_uuid_or_none(row.get("saving_id")),
        correction=correction and reason is None,
    )


def _visible(conn: object, table: str, row_id: UUID, *, extra: str | None = None) -> None:
    suffix = "" if extra is None else f" and {extra}"
    with conn.cursor() as cur:
        cur.execute(f"select id from {table} where id = %s{suffix}", (row_id,))
        if cur.fetchone() is None:
            raise NotFoundError(details={"resource": table})


def _visible_optional(conn: object, table: str, row_id: UUID | None) -> None:
    if row_id is not None:
        _visible(conn, table, row_id)


def _is_current(conn: object, saving_id: UUID) -> bool:
    with conn.cursor() as cur:
        cur.execute("select 1 from current_saving_record where id = %s", (saving_id,))
        return cur.fetchone() is not None


def _lock_pending_saving(conn: object, saving_id: UUID) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from saving_record where id = %s and status = 'pending' for update",
            (saving_id,),
        )
        return cur.fetchone() is not None


def _saving_row(conn: object, saving_id: UUID) -> dict[str, object]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("select * from saving_record where id = %s", (saving_id,))
        row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "saving_record"})
    return dict(row)


def _purchase(row: dict[str, object]) -> PurchaseRecord:
    return PurchaseRecord(
        id=UUID(str(row["id"])),
        workspace_product_id=UUID(str(row["workspace_product_id"])),
        supplier_id=_uuid_or_none(row.get("supplier_id")),
        quotation_line_id=_uuid_or_none(row.get("quotation_line_id")),
        match_decision_id=_uuid_or_none(row.get("match_decision_id")),
        landed_cost_id=_uuid_or_none(row.get("landed_cost_id")),
        purchase_order_line_id=_uuid_or_none(row.get("purchase_order_line_id")),
        quantity=Decimal(str(row["quantity"])),
        base_unit=str(row["base_unit"]),
        unit_price=Money(
            amount=Decimal(str(row["unit_price_amount"])),
            currency=str(row["unit_price_currency"]),
        ),
        total_paid=Money(
            amount=Decimal(str(row["total_paid_amount"])),
            currency=str(row["total_paid_currency"]),
        ),
        delivery_result=str(row["delivery_result"]),
        ordered_at=row.get("ordered_at"),
        delivered_at=row.get("delivered_at"),
        recorded_by=UUID(str(row["recorded_by"])),
        recorded_at=row["recorded_at"],
        notes=row.get("notes"),
        recording_source=str(row.get("recording_source") or "manual"),
    )


def _saving(row: dict[str, object]) -> SavingRecord:
    return SavingRecord(
        id=UUID(str(row["id"])),
        purchase_record_id=UUID(str(row["purchase_record_id"])),
        workspace_product_id=UUID(str(row["workspace_product_id"])),
        supplier_id=_uuid_or_none(row.get("supplier_id")),
        status=str(row["status"]),
        baseline_policy=str(row["baseline_policy"]),
        baseline_source_landed_cost_ids=[
            UUID(str(item)) for item in row["baseline_source_landed_cost_ids"]
        ],
        baseline_source_po_line_ids=(
            None
            if row.get("baseline_source_po_line_ids") is None
            else [UUID(str(item)) for item in row["baseline_source_po_line_ids"]]
        ),
        baseline_unit_price=_money_or_none(
            row.get("baseline_unit_price_amount"),
            row.get("baseline_unit_price_currency"),
        ),
        baseline_value=_money_or_none(
            row.get("baseline_value_amount"),
            row.get("baseline_value_currency"),
        ),
        actual_value=Money(
            amount=Decimal(str(row["actual_value_amount"])),
            currency=str(row["actual_value_currency"]),
        ),
        delta=_money_or_none(row.get("delta_amount"), row.get("delta_currency")),
        calculation_version=str(row["calculation_version"]),
        calculation_inputs=dict(row["calculation_inputs"]),
        recorded_by=UUID(str(row["recorded_by"])),
        recorded_at=row["recorded_at"],
        verified_by=_uuid_or_none(row.get("verified_by")),
        verified_at=row.get("verified_at"),
    )


def _money_or_none(amount: object, currency: object) -> Money | None:
    if amount is None:
        return None
    return Money(amount=Decimal(str(amount)), currency=str(currency))


def _uuid_or_none(value: object) -> UUID | None:
    return None if value is None else UUID(str(value))


def _encode_cursor(offset: int) -> str:
    raw = json.dumps({"offset": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        offset = json.loads(raw.decode("utf-8"))["offset"]
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise UnprocessableEntityError(details={"cursor": "invalid"}) from exc
    if not isinstance(offset, int) or offset < 0:
        raise UnprocessableEntityError(details={"cursor": "invalid"})
    return offset


def load_purchase_for_saving(conn: object, purchase_id: UUID) -> PurchaseRecord:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("select * from purchase_record where id = %s", (purchase_id,))
        row = cur.fetchone()
    if row is None:
        raise NotFoundError(details={"resource": "purchase_record"})
    return _purchase(dict(row))
