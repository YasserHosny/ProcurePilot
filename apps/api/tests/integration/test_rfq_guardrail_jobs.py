"""Spec 026: a guardrail evaluation can be queued for an RFQ, not only for a quotation (PPS-246).

After a link is removed or moved, no rfq_response is left to find the RFQ from, yet the RFQ the
link left may now be able to fire (a pending reply is gone). The job carries the RFQ instead; the
worker trusts it only for the job's own tenant.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from uuid import UUID

import psycopg
import pytest

from integration.catalogue_helpers import delete_committed_workspaces
from integration.fixtures.rfq_link import LinkWorkspace, build_link_workspace
from procurepilot_api.config import get_settings
from procurepilot_api.modules.ingestion.guardrail_jobs import enqueue_guardrail_evaluation_for_rfq
from procurepilot_api.workers import email_ingestion_worker
from procurepilot_api.workers.email_ingestion_worker import _process_job

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


@pytest.fixture
def two_tenants() -> Iterator[tuple[LinkWorkspace, LinkWorkspace]]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            alpha = build_link_workspace(cur, "gr-alpha")
            beta = build_link_workspace(cur, "gr-beta")
        conn.commit()
    try:
        yield alpha, beta
    finally:
        delete_committed_workspaces([alpha.tenant_id, beta.tenant_id])


def _jobs(tenant_id: UUID) -> list[dict]:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select id, tenant_id, job_type, status, payload, attempts, max_attempts "
                "from ingestion_jobs where tenant_id = %s and job_type = 'guardrail_eval'",
                (tenant_id,),
            )
            names = [column.name for column in cur.description]
            return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def _job(tenant_id: UUID, payload: dict) -> dict:
    with psycopg.connect(TEST_DATABASE_URL or "", prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "insert into ingestion_jobs (tenant_id, job_type, payload) "
                "values (%s, 'guardrail_eval', %s::jsonb) "
                "returning id, tenant_id, job_type, status, payload, attempts, max_attempts",
                (tenant_id, json.dumps(payload)),
            )
            names = [column.name for column in cur.description]
            row = dict(zip(names, cur.fetchone(), strict=True))
        conn.commit()
    return row


@pytest.fixture
def evaluated(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    calls: list[UUID] = []

    def _record(_settings: object, _conn: object, *, tenant_id: UUID, rfq_id: UUID) -> None:
        calls.append(rfq_id)

    monkeypatch.setattr(email_ingestion_worker, "_evaluate_guardrails_for_rfq", _record)
    return calls


def test_an_evaluation_is_queued_for_an_rfq(
    two_tenants: tuple[LinkWorkspace, LinkWorkspace],
) -> None:
    alpha, _beta = two_tenants
    enqueue_guardrail_evaluation_for_rfq(
        get_settings(), tenant_id=alpha.tenant_id, rfq_id=alpha.rfq_id
    )
    jobs = _jobs(alpha.tenant_id)
    assert [job["payload"] for job in jobs] == [{"rfq_id": str(alpha.rfq_id)}]


def test_the_worker_evaluates_the_queued_rfq(
    two_tenants: tuple[LinkWorkspace, LinkWorkspace], evaluated: list[UUID]
) -> None:
    alpha, _beta = two_tenants
    job = _job(alpha.tenant_id, {"rfq_id": str(alpha.rfq_id)})
    assert _process_job(get_settings(), job) == "completed"
    assert evaluated == [alpha.rfq_id]


def test_the_worker_ignores_another_tenants_rfq(
    two_tenants: tuple[LinkWorkspace, LinkWorkspace], evaluated: list[UUID]
) -> None:
    alpha, beta = two_tenants
    job = _job(alpha.tenant_id, {"rfq_id": str(beta.rfq_id)})
    assert _process_job(get_settings(), job) == "completed"
    assert evaluated == []


def test_a_job_with_neither_a_quotation_nor_an_rfq_fails(
    two_tenants: tuple[LinkWorkspace, LinkWorkspace], evaluated: list[UUID]
) -> None:
    alpha, _beta = two_tenants
    job = _job(alpha.tenant_id, {})
    assert _process_job(get_settings(), job) == "failed"
    assert evaluated == []
