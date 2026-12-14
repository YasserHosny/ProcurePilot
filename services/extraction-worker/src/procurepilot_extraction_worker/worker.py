from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import NamedTuple
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import UUID

import psycopg
from procurepilot_logging import new_trace_id, set_trace_id

from procurepilot_extraction_worker import db
from procurepilot_extraction_worker.dates import parse_extracted_date
from procurepilot_extraction_worker.models import ExtractedField, ExtractedLine, ExtractionResult
from procurepilot_extraction_worker.providers import FakeExtractionProvider
from procurepilot_extraction_worker.settings import WorkerSettings, get_settings
from procurepilot_extraction_worker.structured_parse import is_structured_mime_type
from procurepilot_extraction_worker.validation import (
    decimal_from_extracted,
    low_confidence_fields,
    validate_arithmetic,
)
from procurepilot_extraction_worker.vat_basis import detect_vat_basis

logger = logging.getLogger(__name__)


class SupplierMatch(NamedTuple):
    supplier_id: UUID | None
    confidence: float | None
    had_candidates: bool


def process_extraction_job(payload: dict[str, str]) -> None:
    set_trace_id(new_trace_id())
    settings = get_settings()
    job_id = UUID(payload["job_id"])
    tenant_id = UUID(payload["tenant_id"])
    quotation_id = UUID(payload["quotation_id"])
    document_id = UUID(payload["document_id"])
    logger.info(
        "extraction job started",
        extra={"job_id": str(job_id), "document_id": str(document_id)},
    )
    # db.connect disables prepared statements (transaction-mode pooler; see db.py).
    with db.connect(settings.database_url) as conn:
        document = _document(conn, tenant_id, document_id)
        _mark_running(conn, job_id)
        try:
            result = _extract(
                settings,
                document_id=document_id,
                document=document,
            )
            tenant_currency, region = _tenant_currency(conn, tenant_id)
            result, parsed_dates, has_unparsed_date = _with_normalised_dates(result, region)
            result = _with_currency_suggestion(result, tenant_currency)
            arithmetic = validate_arithmetic(result)
            _persist_result(conn, tenant_id, quotation_id, result, arithmetic.status)
            supplier_match = _match_supplier(conn, tenant_id, result.header)
            review_reason = _review_reason(
                result,
                arithmetic.status,
                settings.confidence_threshold,
                supplier_match,
                has_unparsed_date=has_unparsed_date,
            )
            if review_reason is not None:
                _upsert_review_task(conn, tenant_id, quotation_id, review_reason)
                quotation_status = "in_review"
            else:
                quotation_status = "extracted"
            _update_quotation_status(
                conn,
                quotation_id,
                quotation_status,
                arithmetic.status,
                result,
                supplier_match,
                parsed_dates,
            )
            _mark_succeeded(conn, job_id, result.method, result.fallback_reason)
            logger.info(
                "extraction job succeeded",
                extra={
                    "job_id": str(job_id),
                    "method": result.method,
                    "fallback_reason": result.fallback_reason,
                    "lines": len(result.lines),
                    "arithmetic": arithmetic.status,
                    "quotation_status": quotation_status,
                },
            )
        except Exception as exc:
            conn.rollback()
            _mark_failed(conn, job_id, {"code": "extraction_failed", "message": str(exc)})
            # Refusal is reserved for unreadable documents or an extraction process failure.
            _refuse_quotation(conn, quotation_id)
            # The `with` block below commits on a clean exit but rolls back on one exiting
            # via an exception — which the `raise` below does. Without this commit, the
            # failure bookkeeping above is silently undone and the job/quotation are left
            # stuck at "queued"/"extracting" forever instead of recording as failed/refused.
            conn.commit()
            logger.exception(
                "extraction job failed",
                extra={"job_id": str(job_id), "document_id": str(document_id)},
            )
            raise


def _extract(
    settings: WorkerSettings, *, document_id: UUID, document: dict[str, object]
) -> ExtractionResult:
    return _with_vat_basis(_extract_document(settings, document_id=document_id, document=document))


def _with_vat_basis(result: ExtractionResult) -> ExtractionResult:
    text = result.source_text or "\n".join(line.original_text for line in result.lines)
    totals: list[Decimal] = []
    complete = bool(result.lines)
    for line in result.lines:
        quantity = line.fields.get("quantity")
        price = line.fields.get("unit_price")
        if quantity is None or price is None or not isinstance(price.value, dict):
            complete = False
            break
        try:
            totals.append(
                decimal_from_extracted(quantity.value)
                * decimal_from_extracted(price.value["amount"])
            )
        except (ValueError, KeyError):
            complete = False
            break
    stated = None
    if result.stated_total is not None and isinstance(result.stated_total.value, dict):
        try:
            stated = decimal_from_extracted(result.stated_total.value["amount"])
        except (ValueError, KeyError):
            pass
    basis = detect_vat_basis(
        text, line_sum=sum(totals, Decimal("0")) if complete else None, stated_total=stated
    )
    if basis is None:
        return result
    header = dict(result.header)
    header["prices_include_vat"] = ExtractedField(
        "prices_include_vat", basis.prices_include_vat, basis.confidence
    )
    header["vat_rate"] = ExtractedField("vat_rate", format(basis.rate, "f"), basis.confidence)
    return replace(result, header=header)


def _extract_document(
    settings: WorkerSettings,
    *,
    document_id: UUID,
    document: dict[str, object],
) -> ExtractionResult:
    mime_type = str(document["mime_type"])
    storage_path = str(document["storage_path"])
    bucket = str(document["storage_bucket"])
    if is_structured_mime_type(mime_type):
        from procurepilot_extraction_worker.structured_parse import parse_structured_content

        logger.info("using structured parser", extra={"mime_type": mime_type})
        content = _download_storage_object(settings, bucket=bucket, path=storage_path)
        return parse_structured_content(content, mime_type=mime_type)
    if settings.provider_mode == "stub":
        logger.info("using stub provider")
        return FakeExtractionProvider().extract(
            document_id=str(document_id), mime_type=mime_type, storage_path=storage_path
        )
    doc_bytes = _download_storage_object(settings, bucket=bucket, path=storage_path)
    common = dict(
        document_id=str(document_id),
        mime_type=mime_type,
        storage_path=storage_path,
        document_bytes=doc_bytes,
    )
    if settings.provider_mode == "azure_di":
        logger.info("using azure_di provider")
        from procurepilot_extraction_worker.azure_di import AzureDocumentIntelligenceProvider

        return AzureDocumentIntelligenceProvider(settings).extract(**common)
    logger.info("using bedrock provider")
    try:
        from procurepilot_extraction_worker.bedrock import BedrockExtractionProvider

        return BedrockExtractionProvider(settings).extract(**common)
    except Exception as exc:
        # No traceback or message: a parse error can quote the model's output, and so the document.
        reason = _fallback_reason(exc)
    logger.warning("bedrock failed, falling back to azure_di", extra={"fallback_reason": reason})
    # Outside the handler, so an Azure failure doesn't chain to (and log) the Bedrock error.
    from procurepilot_extraction_worker.azure_di import AzureDocumentIntelligenceProvider

    result = AzureDocumentIntelligenceProvider(settings).extract(**common)
    return replace(result, fallback_reason=reason)


def _fallback_reason(exc: BaseException) -> str:
    """A fixed reason code for the fallback: the AWS error code if AWS answered (the provider wraps
    its error, so look down the chain), else the exception's class."""
    seen: BaseException | None = exc
    for _ in range(10):  # a chain can, rarely, loop
        if seen is None:
            break
        response = getattr(seen, "response", None)
        if isinstance(response, dict):
            code = response.get("Error", {}).get("Code")
            if isinstance(code, str) and code.isidentifier():
                return code
        seen = seen.__cause__ or seen.__context__
    return type(exc).__name__


def _persist_result(
    conn: psycopg.Connection,
    tenant_id: UUID,
    quotation_id: UUID,
    result: ExtractionResult,
    arithmetic_status: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from field_extraction where tenant_id = %s and quotation_id = %s",
            (tenant_id, quotation_id),
        )
        cur.execute(
            "delete from quotation_line where tenant_id = %s and quotation_id = %s",
            (tenant_id, quotation_id),
        )
        for line in result.lines:
            pack_count = _safe_numeric(_field_value(line, "pack_count"))
            unit_size = _safe_numeric(_field_value(line, "unit_size"))
            if (pack_count is None) != (unit_size is None):
                pack_count = None
                unit_size = None
            cur.execute(
                """
                insert into quotation_line (
                  tenant_id, quotation_id, line_number, original_text, quantity, pack_count,
                  unit_size, pack_unit, unit_price_amount, unit_price_currency, vat_rate,
                  delivery_fee_amount, delivery_fee_currency, discount_amount, discount_currency
                ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                returning id
                """,
                (
                    tenant_id,
                    quotation_id,
                    line.line_number,
                    line.original_text,
                    _safe_numeric(_field_value(line, "quantity")),
                    pack_count,
                    unit_size,
                    _normalise_pack_unit(_field_value(line, "pack_unit")),
                    _money_amount(line, "unit_price"),
                    _money_currency(line, "unit_price"),
                    _safe_numeric(_field_value(line, "vat_rate")),
                    _money_amount(line, "delivery_fee"),
                    _money_currency(line, "delivery_fee"),
                    _money_amount(line, "discount"),
                    _money_currency(line, "discount"),
                ),
            )
            line_id = cur.fetchone()[0]
            for field in line.fields.values():
                _insert_field(
                    cur,
                    tenant_id,
                    quotation_id,
                    "quotation_line",
                    line_id,
                    field,
                    result,
                )
        for field in result.header.values():
            _insert_field(cur, tenant_id, quotation_id, "quotation", quotation_id, field, result)
        if result.stated_total is not None:
            _insert_field(
                cur,
                tenant_id,
                quotation_id,
                "quotation",
                quotation_id,
                result.stated_total,
                result,
            )
        if result.suggested_currency:
            _insert_field(
                cur,
                tenant_id,
                quotation_id,
                "quotation",
                quotation_id,
                ExtractedField("suggested_currency", result.suggested_currency, 0.0),
                result,
            )
        if arithmetic_status == "mismatch":
            _upsert_review_task(conn, tenant_id, quotation_id, "arithmetic_mismatch")


def _insert_field(
    cur: psycopg.Cursor,
    tenant_id: UUID,
    quotation_id: UUID,
    entity_type: str,
    entity_id: UUID,
    field: ExtractedField,
    result: ExtractionResult,
) -> None:
    cur.execute(
        """
        insert into field_extraction (
          tenant_id, quotation_id, entity_type, entity_id, field_name, extracted_value,
          confidence, source_page, source_region, extraction_method, model_version
        ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        on conflict (tenant_id, entity_type, entity_id, field_name) do update set
          extracted_value = excluded.extracted_value,
          confidence = excluded.confidence,
          source_page = excluded.source_page,
          source_region = excluded.source_region,
          extraction_method = excluded.extraction_method,
          model_version = excluded.model_version
        """,
        (
            tenant_id,
            quotation_id,
            entity_type,
            entity_id,
            field.name,
            psycopg.types.json.Jsonb(field.value),
            f"{field.confidence:.4f}",
            field.source_page,
            (
                psycopg.types.json.Jsonb(field.source_region)
                if field.source_region is not None
                else None
            ),
            result.method,
            result.model_version,
        ),
    )


def _update_quotation_status(
    conn: psycopg.Connection,
    quotation_id: UUID,
    status: str,
    arithmetic_status: str,
    result: ExtractionResult,
    supplier_match: SupplierMatch,
    parsed_dates: dict[str, str | None],
) -> None:
    stated = result.stated_total.value if result.stated_total is not None else None
    currency = stated.get("currency") if isinstance(stated, dict) else None
    amount = stated.get("amount") if isinstance(stated, dict) and currency else None
    currency = currency or None
    header = result.header
    with conn.cursor() as cur:
        cur.execute(
            """
            update quotation
            set status = %s, currency = coalesce(%s, currency), issue_date = %s,
                expiry_date = %s, stated_total_amount = %s, stated_total_currency = %s,
                arithmetic_status = %s, suggested_supplier_id = %s,
                supplier_match_confidence = %s, prices_include_vat = %s,
                printed_without_currency = %s
            where id = %s
            """,
            (
                status,
                _header_value(header, "currency"),
                parsed_dates.get("issue_date"),
                parsed_dates.get("expiry_date"),
                amount,
                currency,
                arithmetic_status,
                supplier_match.supplier_id,
                supplier_match.confidence,
                bool(_header_value(header, "prices_include_vat")),
                # PPS-298: only Azure reports positive evidence of a document with no currency.
                result.method == "azure_di" and "printed_without_currency" in result.warnings,
                quotation_id,
            ),
        )
        rate = _header_value(header, "vat_rate")
        if rate is not None:
            cur.execute(
                "update quotation_line ql set vat_rate = %s where ql.quotation_id = %s "
                "and not exists (select 1 from field_extraction fe "
                "where fe.quotation_id = ql.quotation_id and fe.entity_type = 'quotation_line' "
                "and fe.entity_id = ql.id and fe.field_name = 'vat_rate')",
                (rate, quotation_id),
            )


def _match_supplier(
    conn: psycopg.Connection,
    tenant_id: UUID,
    header: dict[str, ExtractedField],
) -> SupplierMatch:
    field = header.get("supplier_name")
    raw_name = field.value if field is not None else None
    supplier_name = str(raw_name).strip() if raw_name is not None else ""
    if not supplier_name:
        return SupplierMatch(None, None, had_candidates=False)

    with conn.cursor() as cur:
        cur.execute(
            """
            select id, similarity(name, %s) as score
            from supplier
            where tenant_id = %s and status != 'archived'
            order by score desc
            limit 1
            """,
            (supplier_name, tenant_id),
        )
        row = cur.fetchone()

    if row is None:
        return SupplierMatch(None, None, had_candidates=False)

    row_id, score = row
    confidence = round(float(score), 3)
    supplier_id = UUID(str(row_id)) if confidence >= 0.35 else None
    return SupplierMatch(supplier_id, confidence, had_candidates=True)


def _review_reason(
    result: ExtractionResult,
    arithmetic_status: str,
    threshold: float,
    supplier_match: SupplierMatch,
    *,
    has_unparsed_date: bool = False,
) -> str | None:
    # A provider can report a clean "succeeded" job while genuinely extracting nothing -- e.g.
    # Azure DI's prebuilt-invoice model not recognising the document as an invoice and its
    # table-extraction fallback finding no table structure either. With zero lines and zero
    # header fields, low_confidence_fields() has nothing to flag (there's nothing to be
    # low-confidence ABOUT), so without this check the quotation silently reaches "extracted"
    # indistinguishable from a genuine, fully-parsed success. Found via T047's live walkthrough:
    # a real PDF quote extracted to zero lines/currency/total with no review task raised.
    if not result.lines and not result.header:
        return "read_failure"
    currency = result.header.get("currency")
    if currency is None or _has_uncurried_money(result):
        # No evidenced currency: nothing is guessed, a human supplies it (FR-011).
        return "currency_unresolved"
    if has_unparsed_date:
        return "date_unparsed"
    if any(
        len([part for part in line.original_text.splitlines() if part.strip()]) >= 2
        for line in result.lines
    ):
        return "merged_line_items"
    if result.expected_line_count is not None and len(result.lines) < result.expected_line_count:
        return "line_count_mismatch"
    if arithmetic_status == "mismatch":
        return "arithmetic_mismatch"
    if (
        result.method in ("azure_di", "bedrock")
        and result.lines
        and arithmetic_status != "reconciled"
    ):
        return "total_unverified"
    if currency.confidence < threshold:
        return "low_confidence"
    if low_confidence_fields(result, threshold):
        return "low_confidence"
    if supplier_match.had_candidates and supplier_match.supplier_id is None:
        return "no_supplier_match"
    return None


def _with_currency_suggestion(
    result: ExtractionResult, tenant_currency: str | None
) -> ExtractionResult:
    if "currency" in result.header and not _has_uncurried_money(result):
        return result
    return replace(result, suggested_currency=tenant_currency)


def _tenant_currency(conn: psycopg.Connection, tenant_id: UUID) -> tuple[str | None, str | None]:
    with conn.cursor() as cur:
        cur.execute("select currency, region from tenant where id = %s", (tenant_id,))
        row = cur.fetchone()
    return (
        (str(row[0]).upper() if row and row[0] else None),
        (str(row[1]).upper() if row and row[1] else None),
    )


def _with_normalised_dates(
    result: ExtractionResult, region: str | None
) -> tuple[ExtractionResult, dict[str, str | None], bool]:
    unparsed = False
    parsed_dates: dict[str, str | None] = {"issue_date": None, "expiry_date": None}

    def normalise(fields: dict[str, ExtractedField]) -> dict[str, ExtractedField]:
        nonlocal unparsed
        updated = dict(fields)
        for name, field in fields.items():
            if not name.endswith("_date"):
                continue
            typed_value = field.typed_value
            raw_value = typed_value if isinstance(typed_value, (date, datetime)) else field.value
            parsed = parse_extracted_date(raw_value, region=region)
            logger.info(
                "date field normalized",
                extra={
                    "field": name,
                    "rule": parsed.rule,
                    "ambiguous": parsed.ambiguous,
                    "region": region,
                },
            )
            if fields is result.header and name in parsed_dates:
                parsed_dates[name] = parsed.value.isoformat() if parsed.value else None
            if parsed.unparsed:
                unparsed = True
                updated[name] = replace(field, confidence=0.0)
                continue  # Keep raw evidence in field_extraction; canonical columns stay NULL.
            confidence = min(field.confidence, 0.5) if parsed.ambiguous else field.confidence
            updated[name] = replace(field, confidence=confidence)
        return updated

    header = normalise(result.header)
    lines = [replace(line, fields=normalise(line.fields)) for line in result.lines]
    return replace(result, header=header, lines=lines), parsed_dates, unparsed


def _upsert_review_task(
    conn: psycopg.Connection,
    tenant_id: UUID,
    quotation_id: UUID,
    reason: str,
) -> None:
    priority = "high" if reason == "arithmetic_mismatch" else "normal"
    with conn.cursor() as cur:
        cur.execute(
            """
            insert into review_task (tenant_id, quotation_id, status, priority, reason)
            values (%s,%s,'open',%s,%s)
            on conflict (tenant_id, quotation_id) where status in ('open','in_progress')
            do update set priority = excluded.priority, reason = excluded.reason
            """,
            (tenant_id, quotation_id, priority, reason),
        )


def _document(conn: psycopg.Connection, tenant_id: UUID, document_id: UUID) -> dict[str, object]:
    with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(
            """
            select id,mime_type,storage_bucket,storage_path
            from document
            where tenant_id = %s and id = %s
            """,
            (tenant_id, document_id),
        )
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("document not found for extraction job")
    return dict(row)


def _download_storage_object(settings: WorkerSettings, *, bucket: str, path: str) -> bytes:
    if not settings.supabase_service_role_key:
        raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY is required for structured extraction")
    encoded_path = quote(path, safe="/")
    url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/{bucket}/{encoded_path}"
    request = Request(
        url,
        headers={
            "apikey": settings.supabase_service_role_key,
            "authorization": f"Bearer {settings.supabase_service_role_key}",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            return response.read()
    except URLError as exc:
        raise RuntimeError("could not download structured quotation document") from exc


def _mark_running(conn: psycopg.Connection, job_id: UUID) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "update extraction_job set status = 'running', started_at = %s where id = %s",
            (datetime.now(UTC), job_id),
        )


def _mark_succeeded(
    conn: psycopg.Connection, job_id: UUID, method: str, fallback_reason: str | None = None
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            update extraction_job
            set status = 'succeeded', attempted_provider = %s, fallback_reason = %s,
                completed_at = %s
            where id = %s
            """,
            (method, fallback_reason, datetime.now(UTC), job_id),
        )


def _mark_failed(conn: psycopg.Connection, job_id: UUID, error: dict[str, object]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            update extraction_job
            set status = 'failed', error = %s, completed_at = %s
            where id = %s
            """,
            (psycopg.types.json.Jsonb(error), datetime.now(UTC), job_id),
        )


def _refuse_quotation(conn: psycopg.Connection, quotation_id: UUID) -> None:
    with conn.cursor() as cur:
        cur.execute("update quotation set status = 'refused' where id = %s", (quotation_id,))


_UNIT_ALIASES: dict[str, str] = {
    "box": "each",
    "boxes": "each",
    "bag": "each",
    "bags": "each",
    "bottle": "each",
    "bottles": "each",
    "can": "each",
    "cans": "each",
    "pack": "each",
    "packs": "each",
    "packet": "each",
    "piece": "each",
    "pieces": "each",
    "pcs": "each",
    "unit": "each",
    "units": "each",
    "ea": "each",
    "each": "each",
    "kg": "kilogram",
    "kilogram": "kilogram",
    "kilograms": "kilogram",
    "kgs": "kilogram",
    "g": "gram",
    "gram": "gram",
    "grams": "gram",
    "l": "litre",
    "litre": "litre",
    "litres": "litre",
    "liter": "litre",
    "liters": "litre",
    "ml": "millilitre",
    "millilitre": "millilitre",
    "millilitres": "millilitre",
    "milliliter": "millilitre",
    "كجم": "kilogram",
    "كيلو": "kilogram",
    "جم": "gram",
    "جرام": "gram",
    "لتر": "litre",
    "مل": "millilitre",
    "صفيحة": "each",
    "شيكارة": "each",
    "كرتونة": "each",
    "علبة": "each",
    "كيس": "each",
    "قطعة": "each",
    "عبوة": "each",
}


def _normalise_pack_unit(raw: object) -> str | None:
    if raw is None:
        return None
    return _UNIT_ALIASES.get(str(raw).strip().lower())


def _safe_numeric(raw: object) -> object | None:
    if raw is None:
        return None
    try:
        return float(str(raw))
    except (ValueError, TypeError):
        return None


def _field_value(line: ExtractedLine, name: str) -> object | None:
    field = line.fields.get(name)
    return field.value if field is not None else None


def _money_amount(line: ExtractedLine, name: str) -> object | None:
    value = _field_value(line, name)
    return value.get("amount") if isinstance(value, dict) and value.get("currency") else None


def _money_currency(line: ExtractedLine, name: str) -> str | None:
    value = _field_value(line, name)
    return str(value["currency"]) if isinstance(value, dict) and value.get("currency") else None


def _has_uncurried_money(result: ExtractionResult) -> bool:
    money_fields = ("unit_price", "delivery_fee", "discount")
    for line in result.lines:
        for name in money_fields:
            value = _field_value(line, name)
            if (
                isinstance(value, dict)
                and value.get("amount") is not None
                and not value.get("currency")
            ):
                return True
    stated = result.stated_total.value if result.stated_total is not None else None
    return (
        isinstance(stated, dict) and stated.get("amount") is not None and not stated.get("currency")
    )


def _header_value(header: dict[str, ExtractedField], name: str) -> object | None:
    field = header.get(name)
    return field.value if field is not None else None
