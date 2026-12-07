"""Turn service for the Grounded Procurement Analyst (R4.2).

Responsibilities (T013):
  1. Classify the member's question via intent.py (FR-005).
  2. If unsupported: persist a turn with an explicit refusal answer, no citations,
     no retrieval call.
  3. If supported: load the pre-scoped input records for that category (thin DB
     fetches here, no business logic), call the matching retrieval.py function.
  4. Persist the immutable turn + citation rows atomically (one transaction; on any
     failure, zero partial rows — matching the atomicity discipline in
     negotiation_briefs.py).
  5. Append an audit event (FR-012) using the same SECURITY DEFINER
     ``record_audit_event`` function called via psycopg — not the Supabase client
     wrapper — so the audit row is committed in the same transaction as the turn rows.
  6. Every persisted/returned turn carries ``release_posture = "g3_unmet"`` (FR-011).

All database access uses the ``_authenticated_db`` pattern from offers/service.py:
  ``set local role authenticated`` + ``set_config('request.jwt.claims', …)`` so
  Postgres RLS policies evaluate the correct tenant_id from the JWT claims.

The loader queries (step 3) are intentionally thin: they fetch pre-scoped records
using tenant_id from the member context and any entity IDs the intent layer resolved.
No business logic lives here — only the data fetch that feeds retrieval.py's pure
functions.

FR-007 cross-tenant guarantee: because every loader query filters by
``tenant_id = member.tenant_id`` AND relies on RLS, a question referencing another
tenant's supplier/product/order IDs silently returns empty results → NoGroundingData.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from procurepilot_api import db
from procurepilot_api.config import Settings, get_settings
from procurepilot_api.deps import CurrentMember
from procurepilot_api.errors import (
    NotFoundError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)
from procurepilot_api.modules.analyst.intent import (
    IntentEntities,
    IntentProvider,
    IntentProviderError,
    IntentResult,
    PriorTurnContext,
    get_intent_provider,
)
from procurepilot_api.modules.analyst.names import CatalogueEntry, Mention, find_mention
from procurepilot_api.modules.analyst.period import period_label, resolve_period
from procurepilot_api.modules.analyst.retrieval import (
    CALCULATION_VERSION,
    AnalystResult,
    CurrencyTotal,
    NoGroundingData,
    OrderRecord,
    OrdersQuotationsInput,
    QuotationRecord,
    ReorderForecastsInput,
    ReorderRecord,
    SavingRecord,
    SpendRecord,
    SpendSavingsInput,
    SupplierPerformanceRiskInput,
    SupplierRiskRecord,
    retrieve_orders_quotations,
    retrieve_reorder_forecasts,
    retrieve_spend_savings,
    retrieve_supplier_performance_risk,
)
from procurepilot_api.modules.analyst.schemas import (
    AnalystCategory,
    AnalystCitationCreate,
    AnalystCitationResponse,
    AnalystConversationList,
    AnalystConversationResponse,
    AnalystTurnResponse,
    CalculationDetail,
    CitationSourceKind,
)

logger = logging.getLogger(__name__)

# Explicit refusal answer text (FR-002, FR-006)
_UNSUPPORTED_ANSWER = (
    "I can't answer that question yet. This analyst only supports questions about "
    "spend and savings, supplier performance and risk, order and quotation history, "
    "and reorder forecasts. Please ask about one of those topics."
)
_NO_GROUNDING_ANSWER_PREFIX = "No data found to answer this question. "

RELEASE_POSTURE: Literal["g3_unmet"] = "g3_unmet"


# ---------------------------------------------------------------------------
# Main service class
# ---------------------------------------------------------------------------


class AnalystService:
    def __init__(
        self,
        settings: Settings | None = None,
        intent_provider: IntentProvider | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._intent_provider = intent_provider or get_intent_provider()

    def ask(
        self,
        *,
        member: CurrentMember,
        question_text: str,
        idempotency_key: UUID,
        bearer_token: str,
        conversation_id: UUID | None = None,
        prior_turn_context: PriorTurnContext | None = None,
    ) -> AnalystConversationResponse:
        """Create a new conversation (or add a turn to an existing one) and answer the question.

        Returns the full AnalystConversationResponse including the new turn.
        """
        with _authenticated_db(self._settings, member) as conn:
            # Idempotency: return existing result if this key was already processed
            existing = _find_by_idempotency_key(conn, member.tenant_id, idempotency_key)
            if existing is not None:
                resp = _build_conversation_response(conn, existing)
                assert resp is not None
                return resp

            # A follow-up turn (FR-008): the caller must be the conversation's own creator —
            # a cross-tenant or cross-member conversation_id resolves to NotFoundError, never
            # a permission-denied error or a raw DB constraint failure (Non-negotiable #3:
            # a cross-tenant read returns "not found", never "forbidden" — do not leak
            # existence). Only load prior-turn context automatically when the caller did not
            # already supply one explicitly.
            if conversation_id is not None:
                conversation_row = _find_conversation(conn, member.tenant_id, conversation_id)
                if conversation_row is None:
                    raise NotFoundError(details={"resource": "analyst_conversation"})
                if UUID(str(conversation_row["creating_member_id"])) != member.membership_id:
                    raise NotFoundError(details={"resource": "analyst_conversation"})
                if prior_turn_context is None:
                    prior_turn_context = _load_prior_turn_context(
                        conn, member.tenant_id, conversation_id
                    )

            # 1. Classify, in the workspace's calendar
            today, timezone = _workspace_calendar(conn, member.tenant_id)
            try:
                intent: IntentResult = self._intent_provider.classify(
                    question=question_text,
                    prior_turn_context=prior_turn_context,
                    today=today,
                )
            except IntentProviderError as exc:
                # The model is unreachable, refused the call (credentials, model access) or replied
                # outside the schema: a clean 503, nothing saved, rather than a 500 (PPS-275). The
                # reason is a fixed phrase, never the question or the reply.
                logger.warning("analyst model unavailable", extra={"reason": str(exc)})
                raise ServiceUnavailableError(details={"dependency": "analyst_model"}) from exc
            if intent.category == AnalystCategory.spend_savings:
                # A period the question names wins over dates the model extracted; stored on the
                # turn's entities so a follow-up keeps it (PPS-272).
                named = resolve_period(question_text, today)
                if named is not None:
                    intent = intent.model_copy(
                        update={
                            "entities": intent.entities.model_copy(
                                update={
                                    "date_range_start": named[0].isoformat(),
                                    "date_range_end": named[1].isoformat(),
                                }
                            )
                        }
                    )

            # The supplier and product the question names, from the workspace's own catalogue.
            named: list[str] = []
            name_answer: NoGroundingData | None = None
            if intent.category != "unsupported":
                intent, named, name_answer = _resolve_names(conn, intent, question_text)

            # 2. Retrieve (or produce refusal)
            if intent.category == "unsupported":
                result: AnalystResult = NoGroundingData(
                    reason="unsupported_category",
                    explanation=_UNSUPPORTED_ANSWER,
                )
                resolved_category = AnalystCategory.spend_savings  # stored sentinel
                is_unsupported = True
            else:
                resolved_category = intent.category
                is_unsupported = False
                result = name_answer or _load_and_retrieve(
                    conn,
                    member=member,
                    category=resolved_category,
                    entities=intent.entities,
                    timezone=timezone,
                    scope=" · ".join(named) or None,
                )

            # 3. Build the answer components
            if is_unsupported:
                answer_text = _UNSUPPORTED_ANSWER
                calculation: CalculationDetail | None = None
                citations: tuple[AnalystCitationCreate, ...] = ()
                next_step_url: str | None = None
            elif isinstance(result, NoGroundingData):
                answer_text = (
                    result.explanation
                    if result.reason in ("ambiguous_name", "name_not_found")
                    else _NO_GROUNDING_ANSWER_PREFIX + result.explanation
                )
                calculation = None
                citations = ()
                next_step_url = None
            else:
                answer_text = result.answer_text
                if named and resolved_category != AnalystCategory.spend_savings:
                    # Spend names its scope with its period; the others lead with it.
                    answer_text = f"{' · '.join(named)}: {answer_text}"
                calculation = result.calculation
                citations = result.citations
                next_step_url = result.next_step_url

            # 4. Persist atomically (conversation + turn + citations + audit)
            if conversation_id is None:
                conversation_id = _insert_conversation(conn, member)

            turn_id = _insert_turn(
                conn,
                member=member,
                conversation_id=conversation_id,
                question_text=question_text,
                category=resolved_category,
                answer_text=answer_text,
                calculation=calculation,
                idempotency_key=idempotency_key,
                is_unsupported=is_unsupported,
                next_step_url=next_step_url,
                entities=None if is_unsupported else intent.entities,
            )
            for citation in citations:
                _insert_citation(conn, member.tenant_id, turn_id, citation)

            # 5. Audit event (FR-012) — committed in the same transaction
            _record_turn_audit(conn, member, conversation_id, turn_id)

            resp = _build_conversation_response(conn, conversation_id)
            assert resp is not None
            return resp

    def get_conversation(
        self, *, member: CurrentMember, conversation_id: UUID
    ) -> AnalystConversationResponse | None:
        with _authenticated_db(self._settings, member) as conn:
            return _build_conversation_response(conn, conversation_id)

    def list_conversations(
        self, *, member: CurrentMember, cursor: str | None = None, limit: int = 50
    ) -> AnalystConversationList:
        after = _decode_conversation_cursor(cursor)
        fetch_limit = min(100, max(1, limit))
        with _authenticated_db(self._settings, member) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                after_clause = ""
                query_params: list[object] = []
                if after is not None:
                    after_clause = "where (created_at, id) < (%s, %s)"
                    query_params.extend(after)
                # RLS scopes both reads. The keyset predicate applies to the outer query.
                cur.execute(
                    f"""
                    select id, created_at,
                           (select count(*) from analyst_conversation) as total_count
                    from analyst_conversation
                    {after_clause}
                    order by created_at desc, id desc
                    limit %s
                    """,
                    (*query_params, fetch_limit + 1),
                )
                rows = cur.fetchall()
            has_more = len(rows) > fetch_limit
            visible_rows = rows[:fetch_limit]

            # Use _build_conversation_response for each row
            items = []
            for row in visible_rows:
                resp = _build_conversation_response(conn, UUID(str(row["id"])))
                if resp is not None:
                    items.append(resp)

            next_cursor = (
                _encode_conversation_cursor(visible_rows[-1]["created_at"], visible_rows[-1]["id"])
                if has_more
                else None
            )
            return AnalystConversationList(
                items=items,
                next_cursor=next_cursor,
                total=rows[0]["total_count"] if rows else (0 if after is None else None),
            )


def get_analyst_service() -> AnalystService:
    return AnalystService()


# ---------------------------------------------------------------------------
# Authenticated psycopg context (mirrors offers/service.py exactly)
# ---------------------------------------------------------------------------


@contextmanager
def _authenticated_db(settings: Settings, member: CurrentMember) -> Iterator[psycopg.Connection]:
    try:
        with db.connect(settings.database_url.get_secret_value()) as conn:
            with conn.cursor() as cur:
                claims = {
                    "sub": str(member.user_id),
                    "tenant_id": str(member.tenant_id),
                    "role": "authenticated",
                    "member_role": member.role.value,
                }
                cur.execute("set local role authenticated")
                cur.execute(
                    "select set_config('request.jwt.claims', %s, true)",
                    (json.dumps(claims),),
                )
            yield conn
    except psycopg.Error as exc:
        raise ServiceUnavailableError(details={"dependency": "database"}) from exc


# ---------------------------------------------------------------------------
# Thin data loaders (one per FR-002 category)
# ---------------------------------------------------------------------------


def _load_and_retrieve(
    conn: psycopg.Connection,
    *,
    member: CurrentMember,
    category: AnalystCategory,
    entities: object,  # IntentEntities
    timezone: str = "UTC",
    scope: str | None = None,
) -> AnalystResult:
    """Fetch pre-scoped records for the category and call the matching retrieval function."""
    if category == AnalystCategory.spend_savings:
        return retrieve_spend_savings(
            _load_spend_savings(conn, member, entities, timezone, scope or "All suppliers")
        )
    if category == AnalystCategory.supplier_performance_risk:
        return retrieve_supplier_performance_risk(
            _load_supplier_performance_risk(conn, member, entities)
        )
    if category == AnalystCategory.orders_quotations:
        return retrieve_orders_quotations(_load_orders_quotations(conn, member, entities))
    if category == AnalystCategory.reorder_forecasts:
        return retrieve_reorder_forecasts(_load_reorder_forecasts(conn, member, entities))
    # Should never reach here, but be safe
    return NoGroundingData(reason="unsupported_category", explanation=_UNSUPPORTED_ANSWER)


_SPEND_CITATIONS = 500

# Spend: orders submitted or later (a draft isn't an order yet and a cancelled order won't be
# paid, PPS-256), dated by the order date; for a product, its lines' gross totals (ADR-020).
_SPEND_SQL = """
    select po.id,
           po.supplier_id,
           po.order_date,
           po.total_currency as currency,
           case when %(product_id)s::uuid is null then po.total_amount
                else (
                  select sum(pol.line_total_amount)
                  from purchase_order_line pol
                  where pol.tenant_id = po.tenant_id
                    and pol.purchase_order_id = po.id
                    and pol.workspace_product_id = %(product_id)s::uuid
                )
           end as amount
    from purchase_order po
    where po.tenant_id = %(tenant_id)s
      and (%(supplier_id)s::uuid is null or po.supplier_id = %(supplier_id)s::uuid)
      and po.status in ('submitted', 'confirmed', 'partially_received', 'received', 'closed')
      and (%(start)s::date is null or po.order_date >= %(start)s::date)
      and (%(end)s::date is null or po.order_date <= %(end)s::date)
      and (
        %(product_id)s::uuid is null
        or exists (
          select 1 from purchase_order_line pol
          where pol.tenant_id = po.tenant_id
            and pol.purchase_order_id = po.id
            and pol.workspace_product_id = %(product_id)s::uuid
        )
      )
"""

# Savings: the money saved is the verified delta (baseline - actual). actual_value is the amount
# paid, and a pending saving (recorded when its order was submitted, ADR-029) isn't counted until
# a person verifies it. A saving falls on its order's date, the date spend uses, or the day it was
# recorded when there is no order.
_SAVINGS_SQL = """
    select * from (
      select sr.id,
             sr.workspace_product_id,
             sr.supplier_id,
             sr.delta_amount,
             sr.delta_currency,
             coalesce(
               po.order_date,
               (pr.ordered_at at time zone %(timezone)s)::date,
               (sr.recorded_at at time zone %(timezone)s)::date
             ) as recorded_on
      from current_saving_record sr
      join purchase_record pr
        on pr.tenant_id = sr.tenant_id and pr.id = sr.purchase_record_id
      left join purchase_order_line pol
        on pol.tenant_id = pr.tenant_id and pol.id = pr.purchase_order_line_id
      left join purchase_order po
        on po.tenant_id = pol.tenant_id and po.id = pol.purchase_order_id
      where sr.tenant_id = %(tenant_id)s
        and sr.status = 'verified'
        and sr.delta_amount is not null
        and (%(supplier_id)s::uuid is null or sr.supplier_id = %(supplier_id)s::uuid)
        and (%(product_id)s::uuid is null or sr.workspace_product_id = %(product_id)s::uuid)
    ) d
    where (%(start)s::date is null or d.recorded_on >= %(start)s::date)
      and (%(end)s::date is null or d.recorded_on <= %(end)s::date)
"""


def _load_spend_savings(
    conn: psycopg.Connection,
    member: CurrentMember,
    entities: object,
    timezone: str = "UTC",
    scope: str | None = None,
) -> SpendSavingsInput:
    """Spend and verified savings for the supplier, product and period the question names.

    Totals cover every matching record; only the citations are capped (PPS-272).
    """
    supplier_id = getattr(entities, "supplier_id", None)
    product_id = getattr(entities, "product_id", None)
    start = _iso_date(getattr(entities, "date_range_start", None))
    end = _iso_date(getattr(entities, "date_range_end", None))
    params = {
        "tenant_id": member.tenant_id,
        "supplier_id": supplier_id,
        "product_id": product_id,
        "start": start,
        "end": end,
        "timezone": timezone,
        "citations": _SPEND_CITATIONS,
    }
    with conn.cursor(row_factory=dict_row) as cur:
        # Totals over every matching record, then the newest few to cite: a currency whose
        # records are all older than the cited ones still counts (FR-004 shows every currency).
        cur.execute(
            f"select currency, sum(amount) as total, count(*) as count "  # noqa: S608
            f"from ({_SPEND_SQL}) f group by currency",
            params,
        )
        spend_totals = _currency_totals(cur.fetchall())
        cur.execute(
            f"select * from ({_SPEND_SQL}) f "  # noqa: S608
            "order by f.order_date desc, f.id limit %(citations)s",
            params,
        )
        spend_rows = cur.fetchall()
        cur.execute(
            f"select delta_currency as currency, sum(delta_amount) as total, count(*) as count "  # noqa: S608
            f"from ({_SAVINGS_SQL}) f group by delta_currency",
            params,
        )
        saving_totals = _currency_totals(cur.fetchall())
        cur.execute(
            f"select * from ({_SAVINGS_SQL}) f "  # noqa: S608
            "order by f.recorded_on desc, f.id limit %(citations)s",
            params,
        )
        saving_rows = cur.fetchall()

    spend_records = tuple(
        SpendRecord(
            id=UUID(str(r["id"])),
            source_kind=CitationSourceKind.purchase_order,
            supplier_id=UUID(str(r["supplier_id"])) if r["supplier_id"] else None,
            product_id=UUID(str(product_id)) if product_id else None,
            amount=Decimal(str(r["amount"])),
            currency=str(r["currency"]),
            recorded_on=_to_date(r["order_date"]),
        )
        for r in spend_rows
    )
    saving_records = tuple(
        SavingRecord(
            id=UUID(str(r["id"])),
            product_id=UUID(str(r["workspace_product_id"])) if r["workspace_product_id"] else None,
            supplier_id=UUID(str(r["supplier_id"])) if r["supplier_id"] else None,
            amount=Decimal(str(r["delta_amount"])),
            currency=str(r["delta_currency"]),
            recorded_on=_to_date(r["recorded_on"]),
        )
        for r in saving_rows
    )
    return SpendSavingsInput(
        spend_records=spend_records,
        saving_records=saving_records,
        spend_totals=spend_totals,
        saving_totals=saving_totals,
        period_label=" · ".join(p for p in (scope, period_label(start, end)) if p),
    )


def _currency_totals(rows: list[dict[str, object]]) -> dict[str, CurrencyTotal]:
    return {
        str(r["currency"]): CurrencyTotal(Decimal(str(r["total"])), int(str(r["count"])))
        for r in rows
    }


def _iso_date(value: object) -> date | None:
    """An ISO date from intent entities, or None when absent or unreadable."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


_SUPPLIER_CATEGORIES = frozenset(
    {
        AnalystCategory.spend_savings,
        AnalystCategory.supplier_performance_risk,
        AnalystCategory.orders_quotations,
    }
)
_PRODUCT_CATEGORIES = frozenset({AnalystCategory.spend_savings, AnalystCategory.reorder_forecasts})
_AMBIGUOUS_LISTED = 5


def _resolve_names(
    conn: psycopg.Connection, intent: IntentResult, question: str
) -> tuple[IntentResult, list[str], NoGroundingData | None]:
    """The supplier and product `question` names, matched to the workspace's catalogue (PPS-273).

    A single match sets its id on the entities, so the turn stores it and a follow-up keeps it,
    and its name is returned to scope the answer. Several matches, or a name the model saw that
    fits none, become the answer instead; what was already matched stays on the entities, so the
    reply to «which one?» keeps it. A question that names none keeps an id the entities already
    carry (a follow-up's). The model's own reading of a name is tried before the question's
    words.
    """
    named: list[str] = []
    for kind, categories, id_field, name_field, load in (
        ("supplier", _SUPPLIER_CATEGORIES, "supplier_id", "supplier_name", _supplier_catalogue),
        ("product", _PRODUCT_CATEGORIES, "product_id", "product_name", _product_catalogue),
    ):
        if intent.category not in categories:
            continue
        entities = intent.entities
        catalogue = load(conn)
        model_name = getattr(entities, name_field, None)
        mention = (find_mention(model_name, catalogue) if model_name else None) or find_mention(
            question, catalogue
        )
        if mention is None:
            if model_name:
                return (
                    intent,
                    [],
                    NoGroundingData(
                        reason="name_not_found",
                        explanation=f"No {kind} named «{model_name}» in this workspace.",
                    ),
                )
            given = _uuid(getattr(entities, id_field, None))
            named += [entry.name for entry in catalogue if entry.id == given]
            continue
        if len(mention.entries) > 1:
            return (
                intent,
                [],
                NoGroundingData(reason="ambiguous_name", explanation=_which_one(kind, mention)),
            )
        intent = intent.model_copy(
            update={"entities": entities.model_copy(update={id_field: str(mention.entries[0].id)})}
        )
        named.append(mention.entries[0].name)
    return intent, named, None


def _which_one(kind: str, mention: Mention) -> str:
    """The answer when a question names several suppliers or products."""
    names = [entry.name for entry in mention.entries]
    if mention.separate:
        listed = ", ".join(f"«{name}»" for name in names)
        return f"The question names {len(names)} {kind}s: {listed}. Ask about one at a time."
    if len(set(names)) == 1:
        return (
            f"«{names[0]}» is the name of {len(names)} {kind}s in this workspace, so the analyst "
            f"can't tell them apart. Give them different names in the catalogue."
        )
    listed = ", ".join(f"«{name}»" for name in names[:_AMBIGUOUS_LISTED])
    more = len(names) - _AMBIGUOUS_LISTED
    return (
        f"«{mention.phrase}» fits {len(names)} {kind}s: {listed}"
        + (f" and {more} more" if more > 0 else "")
        + ". Ask again with the full name."
    )


def _supplier_catalogue(conn: psycopg.Connection) -> list[CatalogueEntry]:
    """The workspace's suppliers (RLS scopes the read to the caller's workspace)."""
    rows = conn.execute("select id, name from supplier order by name, id").fetchall()
    return [CatalogueEntry(UUID(str(r[0])), str(r[1])) for r in rows]


def _product_catalogue(conn: psycopg.Connection) -> list[CatalogueEntry]:
    """The workspace's products with their confirmed aliases (RLS-scoped)."""
    rows = conn.execute(
        """
        select wp.id, wp.tenant_name,
               coalesce(array_agg(pa.alias_text) filter (where pa.id is not null), '{}')
        from workspace_product wp
        left join product_alias pa
          on pa.tenant_id = wp.tenant_id and pa.workspace_product_id = wp.id
        group by wp.id, wp.tenant_name
        order by wp.tenant_name, wp.id
        """
    ).fetchall()
    return [CatalogueEntry(UUID(str(r[0])), str(r[1]), tuple(r[2])) for r in rows]


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _workspace_calendar(conn: psycopg.Connection, tenant_id: UUID) -> tuple[date, str]:
    """Today in the workspace's reporting time zone, and that zone (UTC when unset or unknown)."""
    row = conn.execute(
        "select reporting_timezone from tenant where id = %s", (tenant_id,)
    ).fetchone()
    name = str(row[0]) if row and row[0] else "UTC"
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        name, zone = "UTC", ZoneInfo("UTC")
    return datetime.now(UTC).astimezone(zone).date(), name


def _load_supplier_performance_risk(
    conn: psycopg.Connection,
    member: CurrentMember,
    entities: object,
) -> SupplierPerformanceRiskInput:
    supplier_id = getattr(entities, "supplier_id", None)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select sss.id,
                   sss.supplier_id,
                   s.name as supplier_name,
                   sss.state,
                   sss.window_end::date as window_end,
                   sss.risk_score,
                   sss.confidence,
                   sss.release_posture
            from supplier_scorecard_snapshot sss
            join supplier s on s.id = sss.supplier_id and s.tenant_id = sss.tenant_id
            where sss.tenant_id = %s
              and sss.rule_version = 'supplier-scorecard-v2'
              and (%s::uuid is null or sss.supplier_id = %s::uuid)
            order by sss.window_end desc, sss.id desc
            limit 200
            """,
            (member.tenant_id, supplier_id, supplier_id),
        )
        rows = cur.fetchall()

        supplier_ids = {UUID(str(r["supplier_id"])) for r in rows}
        latest_brief_by_supplier: dict[UUID, UUID] = {}
        if supplier_ids:
            cur.execute(
                """
                select distinct on (supplier_id) supplier_id, id
                from negotiation_brief
                where tenant_id = %s and supplier_id = any(%s)
                order by supplier_id, created_at desc
                """,
                (member.tenant_id, list(supplier_ids)),
            )
            latest_brief_by_supplier = {
                UUID(str(r["supplier_id"])): UUID(str(r["id"])) for r in cur.fetchall()
            }

    snapshots = tuple(
        SupplierRiskRecord(
            id=UUID(str(r["id"])),
            supplier_id=UUID(str(r["supplier_id"])),
            supplier_name=str(r["supplier_name"]),
            risk_level=_risk_level_from_score(r.get("risk_score")),
            risk_score=_extract_total_risk_score(r.get("risk_score")),
            state=str(r["state"]),
            window_end=_to_date(r["window_end"]),
            latest_negotiation_brief_id=latest_brief_by_supplier.get(UUID(str(r["supplier_id"]))),
        )
        for r in rows
    )
    return SupplierPerformanceRiskInput(snapshots=snapshots)


def _load_orders_quotations(
    conn: psycopg.Connection,
    member: CurrentMember,
    entities: object,
) -> OrdersQuotationsInput:
    supplier_id = getattr(entities, "supplier_id", None)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select po.id,
                   po.supplier_id,
                   po.status,
                   po.total_amount,
                   po.total_currency,
                   po.order_date,
                   po.expected_delivery_date
            from purchase_order po
            where po.tenant_id = %s
              and (%s::uuid is null or po.supplier_id = %s::uuid)
            order by po.order_date desc
            limit 200
            """,
            (member.tenant_id, supplier_id, supplier_id),
        )
        order_rows = cur.fetchall()
        # quotation_line has no direct product column — the match is via match_decision,
        # the same table the rest of the app uses to resolve a line to a workspace product.
        cur.execute(
            """
            select ql.id,
                   q.supplier_id,
                   md.matched_workspace_product_id as product_id,
                   ql.unit_price_amount,
                   ql.unit_price_currency,
                   q.issue_date
            from quotation_line ql
            join quotation q on q.tenant_id = ql.tenant_id and q.id = ql.quotation_id
            left join current_match_decision md
              on md.tenant_id = ql.tenant_id and md.quotation_line_id = ql.id
            where q.tenant_id = %s
              and (%s::uuid is null or q.supplier_id = %s::uuid)
              and ql.unit_price_amount is not null
            order by q.issue_date desc
            limit 200
            """,
            (member.tenant_id, supplier_id, supplier_id),
        )
        quotation_rows = cur.fetchall()

    orders = tuple(
        OrderRecord(
            id=UUID(str(r["id"])),
            supplier_id=UUID(str(r["supplier_id"])),
            status=str(r["status"]),
            total_amount=Decimal(str(r["total_amount"])),
            currency=str(r["total_currency"]),
            order_date=_to_date(r["order_date"]),
            expected_delivery_date=r["expected_delivery_date"],
        )
        for r in order_rows
    )
    quotations = tuple(
        QuotationRecord(
            id=UUID(str(r["id"])),
            supplier_id=UUID(str(r["supplier_id"])) if r["supplier_id"] else None,
            product_id=UUID(str(r["product_id"])) if r["product_id"] else None,
            unit_price_amount=Decimal(str(r["unit_price_amount"])),
            currency=str(r["unit_price_currency"]),
            created_at=_to_date(r["issue_date"]) if r["issue_date"] else date.today(),
        )
        for r in quotation_rows
    )
    return OrdersQuotationsInput(orders=orders, quotations=quotations)


def _load_reorder_forecasts(
    conn: psycopg.Connection,
    member: CurrentMember,
    entities: object,
) -> ReorderForecastsInput:
    product_id = getattr(entities, "product_id", None)
    with conn.cursor(row_factory=dict_row) as cur:
        # suggested_quantity lives on demand_forecast, not reorder_proposal — a proposal is
        # a human-facing wrapper around one forecast snapshot. This schema has no genuine
        # urgency concept (demand_forecast.confidence describes the forecast's statistical
        # confidence, not business urgency) — inventing one from an unrelated field would be
        # exactly the fabricated-signal Constitution Principle I forbids, so urgency stays
        # unset here rather than being approximated from a field that means something else.
        cur.execute(
            """
            select rp.id,
                   rp.workspace_product_id as product_id,
                   df.suggested_quantity as proposed_quantity,
                   rp.status,
                   rp.created_at::date as created_at
            from reorder_proposal rp
            join demand_forecast df
              on df.tenant_id = rp.tenant_id and df.id = rp.demand_forecast_id
            where rp.tenant_id = %s
              and (%s::uuid is null or rp.workspace_product_id = %s::uuid)
            order by rp.created_at desc
            limit 200
            """,
            (member.tenant_id, product_id, product_id),
        )
        rows = cur.fetchall()

    proposals = tuple(
        ReorderRecord(
            id=UUID(str(r["id"])),
            product_id=UUID(str(r["product_id"])),
            proposed_quantity=(
                Decimal(str(r["proposed_quantity"])) if r["proposed_quantity"] else Decimal(0)
            ),
            status=str(r["status"]),
            created_at=_to_date(r["created_at"]),
            urgency=r.get("urgency"),
        )
        for r in rows
    )
    return ReorderForecastsInput(proposals=proposals)


# ---------------------------------------------------------------------------
# DB write helpers
# ---------------------------------------------------------------------------


def _find_by_idempotency_key(
    conn: psycopg.Connection,
    tenant_id: UUID,
    idempotency_key: UUID,
) -> UUID | None:
    """Return the conversation_id if this idempotency key was already used."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select at.conversation_id
            from analyst_turn at
            where at.tenant_id = %s and at.idempotency_key = %s
            limit 1
            """,
            (tenant_id, str(idempotency_key)),
        )
        row = cur.fetchone()
    return UUID(str(row[0])) if row else None


def _find_conversation(
    conn: psycopg.Connection,
    tenant_id: UUID,
    conversation_id: UUID,
) -> dict[str, object] | None:
    """Return the conversation row (scoped to tenant) or None — used for the FR-008
    follow-up ownership check. Relies on the tenant filter, not RLS alone, so the
    caller gets a clean None (-> NotFoundError) rather than an RLS-driven empty read
    that could be confused with a real absence at a different layer."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "select id, creating_member_id from analyst_conversation "
            "where tenant_id = %s and id = %s",
            (tenant_id, conversation_id),
        )
        return cur.fetchone()


def _load_prior_turn_context(
    conn: psycopg.Connection,
    tenant_id: UUID,
    conversation_id: UUID,
) -> PriorTurnContext | None:
    """Load the immediately preceding turn's category + entities for FR-008 follow-up
    resolution — only the latest turn, never the full conversation history."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select category, entities, is_unsupported
            from analyst_turn
            where tenant_id = %s and conversation_id = %s
            order by created_at desc, id desc
            limit 1
            """,
            (tenant_id, conversation_id),
        )
        row = cur.fetchone()
    if row is None or row["is_unsupported"]:
        # An unsupported-refusal turn stores a meaningless sentinel category — there is
        # nothing real to inherit from it, so treat this exactly like no prior turn at all.
        return None
    entities_raw = row["entities"]
    if isinstance(entities_raw, str):
        entities_raw = json.loads(entities_raw)
    return PriorTurnContext(
        category=AnalystCategory(str(row["category"])),
        entities=IntentEntities.model_validate(entities_raw) if entities_raw else IntentEntities(),
    )


def _insert_conversation(
    conn: psycopg.Connection,
    member: CurrentMember,
) -> UUID:
    with conn.cursor() as cur:
        cur.execute(
            """
            insert into analyst_conversation (tenant_id, creating_member_id)
            values (%s, %s)
            returning id
            """,
            (member.tenant_id, member.membership_id),
        )
        row = cur.fetchone()
        assert row is not None
        return UUID(str(row[0]))


def _insert_turn(
    conn: psycopg.Connection,
    *,
    member: CurrentMember,
    conversation_id: UUID,
    question_text: str,
    category: AnalystCategory,
    answer_text: str,
    calculation: CalculationDetail | None,
    idempotency_key: UUID,
    is_unsupported: bool,
    next_step_url: str | None = None,
    entities: IntentEntities | None = None,
) -> UUID:
    calculation_json = calculation.model_dump(mode="json") if calculation else None
    entities_json = entities.model_dump(mode="json") if entities is not None else None
    with conn.cursor() as cur:
        cur.execute(
            """
            insert into analyst_turn (
                tenant_id, conversation_id, creating_member_id,
                question_text, category, answer_text, calculation_version,
                release_posture, next_step_url, calculation, idempotency_key,
                is_unsupported, entities
            ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb)
            returning id
            """,
            (
                member.tenant_id,
                conversation_id,
                member.membership_id,
                question_text,
                category.value,
                answer_text,
                CALCULATION_VERSION,
                RELEASE_POSTURE,
                next_step_url,
                Jsonb(calculation_json) if calculation_json is not None else None,
                str(idempotency_key),
                is_unsupported,
                Jsonb(entities_json) if entities_json is not None else None,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return UUID(str(row[0]))


def _citation_column(source_kind: CitationSourceKind) -> str:
    """analyst_turn_citation has one nullable FK column per source kind (mirroring
    supplier_scorecard_evidence's typed-reference-per-row pattern), not a generic
    (source_kind, source_id) pair — the column name is always f"{kind}_id"."""
    return f"{source_kind.value}_id"


def _citation_from_row(row: dict[str, object]) -> AnalystCitationResponse:
    """Recover (source_kind, source_id) from whichever of the 7 typed FK columns is
    non-null — the migration's check constraint guarantees exactly one is."""
    for kind in CitationSourceKind:
        value = row.get(_citation_column(kind))
        if value is not None:
            return AnalystCitationResponse(
                id=UUID(str(row["id"])),
                turn_id=UUID(str(row["turn_id"])),
                source_kind=kind,
                source_id=UUID(str(value)),
                created_at=row["created_at"],  # type: ignore[arg-type]
            )
    raise ValueError(f"analyst_turn_citation row {row['id']} has no non-null source column")


def _insert_citation(
    conn: psycopg.Connection,
    tenant_id: UUID,
    turn_id: UUID,
    citation: AnalystCitationCreate,
) -> None:
    column = _citation_column(citation.source_kind)
    with conn.cursor() as cur:
        cur.execute(
            # nosec: `column` is built from the CitationSourceKind enum, never user input.
            f"insert into analyst_turn_citation (tenant_id, turn_id, {column}) "  # noqa: S608
            "values (%s, %s, %s)",
            (tenant_id, turn_id, citation.source_id),
        )


def _record_turn_audit(
    conn: psycopg.Connection,
    member: CurrentMember,
    conversation_id: UUID,
    turn_id: UUID,
) -> None:
    """Append an audit event in the same transaction (FR-012)."""
    with conn.cursor() as cur:
        cur.execute(
            "select record_audit_event(%s, 'success'::audit_outcome, %s, %s, %s, %s::jsonb, null)",
            (
                "analyst_turn.created",
                member.tenant_id,
                member.membership_id,
                member.email,
                Jsonb({"conversation_id": str(conversation_id), "turn_id": str(turn_id)}),
            ),
        )


def _build_conversation_response(
    conn: psycopg.Connection,
    conversation_id: UUID,
) -> AnalystConversationResponse | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            select id, tenant_id, creating_member_id, created_at
            from analyst_conversation
            where id = %s
            """,
            (conversation_id,),
        )
        conv = cur.fetchone()
        if conv is None:
            return None

        cur.execute(
            """
            select id, conversation_id, creating_member_id, question_text, category,
                   answer_text, calculation_version, release_posture, next_step_url,
                   calculation, created_at
            from analyst_turn
            where conversation_id = %s
            order by created_at asc, id asc
            """,
            (conversation_id,),
        )
        turn_rows = cur.fetchall()

        turns = []
        for tr in turn_rows:
            cur.execute(
                """
                select id, turn_id, created_at,
                       purchase_order_id, quotation_line_id, landed_cost_id,
                       saving_record_id, supplier_scorecard_snapshot_id,
                       delivery_receipt_id, reorder_proposal_id
                from analyst_turn_citation
                where turn_id = %s
                order by id asc
                """,
                (tr["id"],),
            )
            citation_rows = cur.fetchall()
            citations = [_citation_from_row(c) for c in citation_rows]
            calc_raw = tr["calculation"]
            if calc_raw is not None:
                if isinstance(calc_raw, str):
                    calc_raw = json.loads(calc_raw)
                calculation = CalculationDetail.model_validate(calc_raw)
            else:
                calculation = None
            turns.append(
                AnalystTurnResponse(
                    id=UUID(str(tr["id"])),
                    conversation_id=UUID(str(tr["conversation_id"])),
                    creating_member_id=UUID(str(tr["creating_member_id"])),
                    question_text=str(tr["question_text"]),
                    category=AnalystCategory(str(tr["category"])),
                    answer_text=str(tr["answer_text"]),
                    calculation_version=str(tr["calculation_version"]),
                    release_posture="g3_unmet",
                    calculation=calculation,
                    citations=citations,
                    next_step_url=tr["next_step_url"],
                    created_at=tr["created_at"],
                )
            )

    return AnalystConversationResponse(
        id=UUID(str(conv["id"])),
        tenant_id=UUID(str(conv["tenant_id"])),
        creating_member_id=UUID(str(conv["creating_member_id"])),
        created_at=conv["created_at"],
        turns=turns,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_date(value: object) -> date:
    """Coerce a psycopg-returned date/str to a Python date."""
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _extract_total_risk_score(risk_score_raw: object) -> Decimal | None:
    if risk_score_raw is None:
        return None
    if isinstance(risk_score_raw, str):
        try:
            risk_score_raw = json.loads(risk_score_raw)
        except json.JSONDecodeError:
            return None
    if isinstance(risk_score_raw, dict):
        total = risk_score_raw.get("total")
        if total is not None:
            return Decimal(str(total))
    return None


def _risk_level_from_score(risk_score_raw: object) -> str | None:
    score = _extract_total_risk_score(risk_score_raw)
    if score is None:
        return None
    if score < Decimal("0.35"):
        return "low"
    if score < Decimal("0.65"):
        return "medium"
    return "high"


def _encode_conversation_cursor(created_at: datetime, conversation_id: object) -> str:
    raw = json.dumps(
        {"created_at": created_at.isoformat(), "id": str(conversation_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_conversation_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
        created_at = datetime.fromisoformat(payload["created_at"])
        conversation_id = UUID(payload["id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise UnprocessableEntityError(details={"cursor": "invalid"}) from exc
    if created_at.tzinfo is None:
        raise UnprocessableEntityError(details={"cursor": "invalid"})
    return created_at, conversation_id
