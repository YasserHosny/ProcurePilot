from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from integration.catalogue_helpers import Workspace, act_as
from procurepilot_api.shared.audit import AuditWriter


@dataclass(frozen=True)
class QuotationFixture:
    document_id: UUID
    quotation_id: UUID
    supplier_id: UUID
    line_id: UUID
    field_id: UUID
    storage_path: str


def ensure_quotation_reference_data(cur: psycopg.Cursor) -> None:
    """`supported_base_unit` grants INSERT to service_role only (chunk 4.2 RLS). Callers may
    already be mid-test in `authenticated` role from an earlier fixture in the same connection,
    so this must not assume it is the first statement run — reset role first, every time."""
    current_role = cur.execute("select current_role").fetchone()
    cur.execute("reset role")
    try:
        cur.execute(
            "insert into supported_base_unit (code,label_en,label_ar,dimension,is_enabled) "
            "values ('kilogram','Kilogram','كيلوغرام','mass',true) on conflict do nothing"
        )
        cur.execute(
            "insert into supported_base_unit (code,label_en,label_ar,dimension,is_enabled) "
            "values ('litre','Litre','لتر','volume',true) on conflict do nothing"
        )
    finally:
        if current_role is not None and current_role[0] == "authenticated":
            cur.execute("set local role authenticated")


def make_supplier(cur: psycopg.Cursor, workspace: Workspace, name: str = "Fresh Supplier") -> UUID:
    supplier_id = uuid4()
    act_as(cur, workspace)
    cur.execute(
        "insert into supplier (id,tenant_id,name) values (%s,%s,%s)",
        (supplier_id, workspace.tenant_id, name),
    )
    return supplier_id


def make_document(
    cur: psycopg.Cursor,
    workspace: Workspace,
    *,
    mime_type: str = "application/pdf",
    filename: str = "quote.pdf",
) -> UUID:
    document_id = uuid4()
    storage_path = f"tenants/{workspace.tenant_id}/quotations/{document_id}/{filename}"
    act_as(cur, workspace)
    cur.execute(
        "insert into document "
        "(id,tenant_id,storage_bucket,storage_path,mime_type,content_hash,created_by) "
        "values (%s,%s,'quotation-documents',%s,%s,%s,%s)",
        (
            document_id,
            workspace.tenant_id,
            storage_path,
            mime_type,
            f"hash-{document_id}",
            workspace.membership_id,
        ),
    )
    return document_id


def make_quotation(
    cur: psycopg.Cursor,
    workspace: Workspace,
    *,
    document_id: UUID | None = None,
    supplier_id: UUID | None = None,
    status: str = "pending",
    arithmetic_status: str | None = None,
) -> UUID:
    quotation_id = uuid4()
    document_id = document_id or make_document(cur, workspace)
    act_as(cur, workspace)
    cur.execute(
        "insert into quotation "
        "(id,tenant_id,document_id,supplier_id,status,currency,arithmetic_status) "
        "values (%s,%s,%s,%s,%s,'GBP',%s)",
        (quotation_id, workspace.tenant_id, document_id, supplier_id, status, arithmetic_status),
    )
    return quotation_id


def make_line(cur: psycopg.Cursor, workspace: Workspace, quotation_id: UUID) -> UUID:
    line_id = uuid4()
    act_as(cur, workspace)
    cur.execute(
        "insert into quotation_line "
        "(id,tenant_id,quotation_id,line_number,original_text,quantity,pack_count,unit_size,"
        "pack_unit,unit_price_amount,unit_price_currency) "
        "values (%s,%s,%s,1,'Tomatoes case 10 kg',2,1,10,'kilogram',12,'GBP')",
        (line_id, workspace.tenant_id, quotation_id),
    )
    return line_id


def make_field(
    cur: psycopg.Cursor,
    workspace: Workspace,
    quotation_id: UUID,
    *,
    entity_id: UUID | None = None,
    entity_type: str = "quotation",
    field_name: str = "currency",
    extracted_value: object = "GBP",
    confidence: Decimal = Decimal("0.9000"),
) -> UUID:
    field_id = uuid4()
    act_as(cur, workspace)
    cur.execute(
        "insert into field_extraction "
        "(id,tenant_id,quotation_id,entity_type,entity_id,field_name,extracted_value,"
        "confidence,extraction_method,model_version) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,'structured_parse','test-fixture-v1')",
        (
            field_id,
            workspace.tenant_id,
            quotation_id,
            entity_type,
            entity_id or quotation_id,
            field_name,
            Jsonb(extracted_value),
            confidence,
        ),
    )
    return field_id


def make_review_task(
    cur: psycopg.Cursor,
    workspace: Workspace,
    quotation_id: UUID,
    *,
    reason: str,
    priority: str = "normal",
) -> UUID:
    task_id = uuid4()
    act_as(cur, workspace)
    cur.execute(
        "insert into review_task (id,tenant_id,quotation_id,reason,priority) "
        "values (%s,%s,%s,%s,%s)",
        (task_id, workspace.tenant_id, quotation_id, reason, priority),
    )
    return task_id


def make_job(cur: psycopg.Cursor, workspace: Workspace, quotation_id: UUID) -> UUID:
    job_id = uuid4()
    act_as(cur, workspace)
    cur.execute(
        "insert into extraction_job (id,tenant_id,quotation_id,status) values (%s,%s,%s,'queued')",
        (job_id, workspace.tenant_id, quotation_id),
    )
    return job_id


def make_extracted_quotation(cur: psycopg.Cursor, workspace: Workspace) -> QuotationFixture:
    ensure_quotation_reference_data(cur)
    supplier_id = make_supplier(cur, workspace)
    document_id = make_document(cur, workspace)
    quotation_id = make_quotation(
        cur,
        workspace,
        document_id=document_id,
        supplier_id=supplier_id,
        status="extracted",
        arithmetic_status="reconciled",
    )
    line_id = make_line(cur, workspace, quotation_id)
    field_id = make_field(cur, workspace, quotation_id, entity_id=quotation_id)
    storage_path = f"tenants/{workspace.tenant_id}/quotations/{document_id}/quote.pdf"
    return QuotationFixture(document_id, quotation_id, supplier_id, line_id, field_id, storage_path)


@contextmanager
def authenticated_scope(conn: psycopg.Connection, claims: str | None) -> Iterator[None]:
    """Run the enclosed statements as `authenticated` with `claims`, scoped to one transaction.

    Tests run through a Supabase transaction-mode pooler, where a session-level `set role` /
    `set_config(..., false)` sticks to whichever server connection ran it and leaks into later,
    unrelated tests that get handed the same backend. `set local` inside an explicit transaction
    is the only form that cannot leak; on an autocommit connection this still commits each
    operation on its own, as PostgREST would. `claims=None` leaves the connection untouched."""
    if claims is None:
        yield
        return
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("set local role authenticated")
            cur.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
        yield


class PsycopgSupabaseClient:
    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        service_role: bool = False,
        claims: str | None = None,
        honor_select: bool = False,
    ) -> None:
        self._conn = conn
        self._service_role = service_role
        self._claims = claims
        self._honor_select = honor_select

    def table(self, name: str) -> PsycopgTableQuery:
        return PsycopgTableQuery(
            self._conn,
            name,
            service_role=self._service_role,
            claims=self._claims,
            honor_select=self._honor_select,
        )

    def rpc(self, name: str, params: dict[str, object]) -> PsycopgRpcQuery:
        return PsycopgRpcQuery(self._conn, name, params, claims=self._claims)


class PsycopgRpcQuery:
    def __init__(
        self,
        conn: psycopg.Connection,
        function: str,
        params: dict[str, object],
        *,
        claims: str | None = None,
    ) -> None:
        self._conn = conn
        self._function = function
        self._params = params
        self._claims = claims

    def execute(self) -> _Response:
        unknown_params = set(self._params) - _RPC_PARAM_TYPES.keys()
        if unknown_params:
            parameter = next(iter(unknown_params))
            raise KeyError(f"Unknown parameter {parameter!r} for RPC function {self._function!r}")
        query = sql.SQL("select * from {}({})").format(
            sql.Identifier(self._function),
            sql.SQL(",").join(
                sql.SQL("{}::{}").format(sql.Placeholder(key), sql.SQL(_RPC_PARAM_TYPES[key]))
                for key in self._params
            ),
        )
        adapted = {
            key: Jsonb(value) if isinstance(value, dict | list) else value
            for key, value in self._params.items()
        }
        with (
            authenticated_scope(self._conn, self._claims),
            self._conn.cursor(row_factory=psycopg.rows.dict_row) as cur,
        ):
            cur.execute(query, adapted)
            rows = cur.fetchall()
        return _Response(
            [
                {key: _adapt_response_value(value) for key, value in dict(row).items()}
                for row in rows
            ]
        )


_RPC_PARAM_TYPES = {
    "p_line_text": "text",
    "p_line_embedding": "vector",
    "p_trigram_threshold": "real",
    "p_semantic_threshold": "real",
    "p_limit": "integer",
    "p_offset": "integer",
    # set_quotation_currency (PPS-298)
    "p_quotation_id": "uuid",
    "p_currency": "text",
}


# (related table, local foreign key, related key), keyed by parent table and embed.
_EMBED_RELATIONS = {
    ("review_task", "quotation"): ("quotation", "quotation_id", "id"),
    ("approval_step", "purchase_request"): ("purchase_request", "purchase_request_id", "id"),
}


def _plain_select_columns(columns: str) -> list[str]:
    """Split top-level columns, leaving embeds to the adapter's existing handling."""
    tokens: list[str] = []
    start, depth = 0, 0
    for index, character in enumerate(columns):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == "," and depth == 0:
            tokens.append(columns[start:index].strip())
            start = index + 1
    tokens.append(columns[start:].strip())
    return [token for token in tokens if token and "(" not in token]


class PsycopgTableQuery:
    def __init__(
        self,
        conn: psycopg.Connection,
        table: str,
        *,
        service_role: bool = False,
        claims: str | None = None,
        honor_select: bool = False,
    ) -> None:
        self._conn = conn
        self._table = table
        self._service_role = service_role
        self._claims = claims
        self._honor_select = honor_select
        self._operation = "select"
        self._payload: dict[str, object] | list[dict[str, object]] | None = None
        self._where: list[tuple[str, str, object]] = []
        self._limit: int | None = None
        self._offset: int | None = None
        self._order: list[tuple[str, bool]] = []
        self._columns = "*"
        self._count: str | None = None

    def select(self, columns: str = "*", *, count: str | None = None) -> PsycopgTableQuery:
        self._operation = "select"
        self._columns = columns
        if count not in (None, "exact"):
            raise NotImplementedError(f"test adapter only supports count='exact', not {count!r}")
        self._count = count
        return self

    def insert(self, payload: dict[str, object] | list[dict[str, object]]) -> PsycopgTableQuery:
        self._operation = "insert"
        self._payload = payload
        return self

    def update(self, payload: dict[str, object]) -> PsycopgTableQuery:
        self._operation = "update"
        self._payload = payload
        return self

    def delete(self) -> PsycopgTableQuery:
        self._operation = "delete"
        return self

    def eq(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, "=", value))
        return self

    def filter(self, column: str, operator: str, value: object) -> PsycopgTableQuery:
        if operator == "is" and value == "null":
            return self.is_(column, "null")
        if operator == "eq":
            return self.eq(column, value)
        if operator == "in" and isinstance(value, list):
            return self.in_(column, value)
        raise NotImplementedError(f"test adapter does not support filter {operator!r}: {value!r}")

    def neq(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, "!=", value))
        return self

    def lt(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, "<", value))
        return self

    def or_(self, expression: str) -> PsycopgTableQuery:
        """Support the approval queue's timestamp/UUID keyset predicate."""
        match = re.fullmatch(
            r"created_at.lt.([^,]+),and\(created_at.eq.([^,]+),id.gt.([^)]+)\)",
            expression,
        )
        if match is None or match[1] != match[2]:
            raise NotImplementedError(f"test adapter does not support or_ {expression!r}")
        self._where.append(("created_at", "keyset", (match[1].strip('"'), match[3])))
        return self

    def gte(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, ">=", value))
        return self

    def lte(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, "<=", value))
        return self

    def ilike(self, column: str, value: object) -> PsycopgTableQuery:
        self._where.append((column, "ilike", value))
        return self

    def is_(self, column: str, value: str) -> PsycopgTableQuery:
        if value != "null":
            raise NotImplementedError("test adapter only supports is_(..., 'null')")
        self._where.append((column, "is", None))
        return self

    def in_(self, column: str, values: list[object]) -> PsycopgTableQuery:
        self._where.append((column, "in", values))
        return self

    def limit(self, value: int) -> PsycopgTableQuery:
        self._limit = value
        return self

    def range(self, start: int, end: int) -> PsycopgTableQuery:
        self._offset = start
        self._limit = end - start + 1
        return self

    def order(self, column: str, *, desc: bool = False) -> PsycopgTableQuery:
        self._order.append((column, desc))
        return self

    def execute(self) -> object:
        current_user: str | None = None
        if self._service_role:
            with self._conn.cursor() as cur:
                cur.execute("select current_user")
                current_user = cur.fetchone()[0]
                cur.execute("reset role")
        try:
            if self._operation == "insert":
                return self._execute_insert()
            if self._operation == "update":
                return self._execute_update()
            if self._operation == "delete":
                query = sql.SQL("delete from {}").format(sql.Identifier(self._table))
                where_sql, params = self._where_sql()
                if where_sql is not None:
                    query += sql.SQL(" where ") + where_sql
                return _Response(self._fetch(query + sql.SQL(" returning *"), params))
            return self._execute_select()
        finally:
            if (
                self._service_role
                and current_user is not None
                and self._conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR
            ):
                with self._conn.cursor() as cur:
                    cur.execute(sql.SQL("set local role {}").format(sql.Identifier(current_user)))

    def _execute_select(self) -> object:
        query = sql.SQL("select * from {}").format(sql.Identifier(self._table))
        if self._honor_select:
            columns = _plain_select_columns(self._columns)
            projection = (
                sql.SQL("*")
                if not columns or "*" in columns
                else sql.SQL(",").join(sql.Identifier(column) for column in columns)
            )
            query = sql.SQL("select {} from {}").format(projection, sql.Identifier(self._table))
        params: list[object] = []
        where_sql, where_params = self._where_sql()
        params.extend(where_params)
        if where_sql is not None:
            query += sql.SQL(" where ") + where_sql
        if self._order:
            query += sql.SQL(" order by ") + sql.SQL(",").join(
                self._order_sql(column, desc) for column, desc in self._order
            )
        if self._limit is not None:
            query += sql.SQL(" limit %s")
            params.append(self._limit)
        if self._offset is not None:
            query += sql.SQL(" offset %s")
            params.append(self._offset)
        rows = self._fetch(query, params)
        if self._count is None:
            return _Response(rows)
        # PostgREST's count=exact: every row matching the filters, ignoring range/limit.
        count_query = sql.SQL("select count(*) as count from {}").format(
            sql.Identifier(self._table)
        )
        if where_sql is not None:
            count_query += sql.SQL(" where ") + where_sql
        return _Response(rows, int(self._fetch(count_query, where_params)[0]["count"]))

    def _relation_sql(self, embed: str) -> tuple[sql.Identifier, sql.SQL]:
        relation = _EMBED_RELATIONS.get((self._table, embed))
        if relation is None:
            raise NotImplementedError(f"unknown embed {embed!r} on {self._table!r}")
        table, local_key, related_key = relation
        join = sql.SQL("{} = {}").format(
            sql.Identifier(self._table, local_key), sql.Identifier(table, related_key)
        )
        return sql.Identifier(table), join

    def _order_sql(self, column: str, desc: bool) -> sql.SQL:
        embedded = re.fullmatch(
            r"(\w+)\((\w+)\)(?:\.(asc|desc))?(?:\.(nullslast|nullsfirst))?", column
        )
        nulls = ""
        if embedded:
            embed, related_column, direction, null_order = embedded.groups()
            table, join = self._relation_sql(embed)
            expression = sql.SQL("(select {} from {} where {})").format(
                sql.Identifier(related_column), table, join
            )
            if direction is not None:
                desc = direction == "desc"
            if null_order is not None:
                nulls = " nulls last" if null_order == "nullslast" else " nulls first"
        else:
            expression = sql.Identifier(column)
        return sql.SQL("{} {}{}").format(
            expression, sql.SQL("desc" if desc else "asc"), sql.SQL(nulls)
        )

    def _execute_insert(self) -> object:
        if self._payload is None:
            raise AssertionError("insert payload is required")
        rows = self._payload if isinstance(self._payload, list) else [self._payload]
        if not rows:
            return _Response([])
        keys = list(rows[0])
        values = sql.SQL(",").join(
            sql.SQL("({})").format(sql.SQL(",").join(sql.Placeholder() for _key in keys))
            for _row in rows
        )
        query = sql.SQL("insert into {} ({}) values {} returning *").format(
            sql.Identifier(self._table),
            sql.SQL(",").join(sql.Identifier(key) for key in keys),
            values,
        )
        return _Response(
            self._fetch(query, [_adapt_value(key, row[key]) for row in rows for key in keys])
        )

    def _execute_update(self) -> object:
        if not isinstance(self._payload, dict):
            raise AssertionError("update payload is required")
        keys = list(self._payload)
        params = [_adapt_value(key, self._payload[key]) for key in keys]
        query = sql.SQL("update {} set {}").format(
            sql.Identifier(self._table),
            sql.SQL(",").join(
                sql.SQL("{} = {}").format(sql.Identifier(key), sql.Placeholder()) for key in keys
            ),
        )
        where_sql, where_params = self._where_sql()
        if where_sql is not None:
            query += sql.SQL(" where ") + where_sql
            params.extend(where_params)
        query += sql.SQL(" returning *")
        return _Response(self._fetch(query, params))

    def _where_sql(self) -> tuple[sql.SQL | None, list[object]]:
        clauses: list[sql.SQL] = []
        params: list[object] = []
        for column, operator, value in self._where:
            if operator == "keyset":
                timestamp, step_id = value
                clauses.append(sql.SQL("(created_at < %s or (created_at = %s and id > %s))"))
                params.extend([timestamp, timestamp, step_id])
                continue
            relation = None
            if "." in column:
                embed, column = column.split(".", maxsplit=1)
                relation = self._relation_sql(embed)
            column_sql = _column_sql(column)
            if operator == "is":
                clause = sql.SQL("{} is null").format(column_sql)
            elif operator == "in":
                values = list(value) if isinstance(value, list) else []
                placeholders = sql.SQL(",").join(sql.Placeholder() for _item in values)
                clause = (
                    sql.SQL("{} in ({})").format(column_sql, placeholders)
                    if values
                    else sql.SQL("false")
                )
                params.extend(values)
            elif operator == "ilike":
                clause = sql.SQL("{} ilike {}").format(column_sql, sql.Placeholder())
                # PostgREST accepts * as a % alias, but preserves escaped characters.
                params.append(re.sub(r"\\.|\*", lambda m: "%" if m[0] == "*" else m[0], str(value)))
            else:
                clause = sql.SQL("{} {} {}").format(
                    column_sql,
                    sql.SQL(operator),
                    sql.Placeholder(),
                )
                params.append(value)
            if relation is not None:
                table, join = relation
                clause = sql.SQL("exists (select 1 from {} where {} and {})").format(
                    table, join, clause
                )
            clauses.append(clause)
        if not clauses:
            return None, params
        return sql.SQL(" and ").join(clauses), params

    def _fetch(self, query: sql.SQL, params: list[object]) -> list[dict[str, object]]:
        with (
            authenticated_scope(self._conn, self._claims),
            self._conn.cursor(row_factory=psycopg.rows.dict_row) as cur,
        ):
            cur.execute(query, params)
            rows = cur.fetchall()
        return [
            {key: _adapt_response_value(value) for key, value in dict(row).items()} for row in rows
        ]


@dataclass(frozen=True)
class _Response:
    data: list[dict[str, object]]
    count: int | None = None


# Columns typed jsonb that this fake client's callers write scalar (not just dict/list) Python
# values into. The real Supabase REST client JSON-encodes every payload value regardless of type,
# so a caller passing a bare string to a jsonb column works there; this raw-SQL stand-in must wrap
# it explicitly or Postgres sees invalid, unquoted JSON.
_JSONB_COLUMNS = {"extracted_value", "corrected_value", "source_region", "error"}


def _adapt_value(column: str, value: object) -> object:
    if value is not None and (isinstance(value, dict | list) or column in _JSONB_COLUMNS):
        return Jsonb(value)
    return value


def _adapt_response_value(value: object) -> object:
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def _column_sql(column: str) -> sql.SQL | sql.Identifier:
    if "->>" in column:
        json_column, json_key = column.split("->>", maxsplit=1)
        return sql.SQL("{}->>{}").format(sql.Identifier(json_column), sql.Literal(json_key))
    return sql.Identifier(column)


def record_audit_on(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    """Record the API's audit events on the test's own connection.

    The API records workspace events over its own database connection (PPS-279). In a test that
    connection is a separate transaction, which cannot see the workspace the test made and never
    committed, so the events would fail their tenant foreign key.
    """

    def _record(_writer: AuditWriter, payload: dict[str, object]) -> None:
        conn.execute(
            "select record_audit_event(%s, %s::audit_outcome, %s::uuid, %s::uuid, %s, "
            "%s::jsonb, %s)",
            (
                payload["action"],
                payload["outcome"],
                payload["tenant_id"],
                payload["actor_membership_id"],
                payload["actor_email"],
                Jsonb(payload["target"]) if payload["target"] is not None else None,
                payload["trace_id"],
            ),
        )

    monkeypatch.setattr(AuditWriter, "_record_server_side", _record)
