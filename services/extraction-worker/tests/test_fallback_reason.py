"""PPS-284: a Bedrock failure that falls back to Azure DI leaves a fixed reason, not document text.

For three months every extraction silently ran on Azure DI because the worker's AWS key was dead,
and the only trace was a warning in logs bunny keeps for days. The fallback now records a reason
code (the AWS error code, or the exception class) on the result and on the extraction job.
"""

from __future__ import annotations

import logging
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError

from procurepilot_extraction_worker import worker
from procurepilot_extraction_worker.models import ExtractionResult
from procurepilot_extraction_worker.settings import WorkerSettings

DOCUMENT_TEXT = "أرز بسمتي 25 كيس SAR 2,125"
_DOCUMENT: dict[str, object] = {
    "mime_type": "application/pdf",
    "storage_path": "q.pdf",
    "storage_bucket": "quotations",
}


def _azure_result() -> ExtractionResult:
    return ExtractionResult(
        method="azure_di", model_version="prebuilt-invoice", header={}, lines=[]
    )


class _Azure:
    def __init__(self, settings: WorkerSettings) -> None:
        pass

    def extract(self, **_: object) -> ExtractionResult:
        return _azure_result()


def _bedrock_raising(exc: Exception) -> type:
    class _Bedrock:
        def __init__(self, settings: WorkerSettings) -> None:
            pass

        def extract(self, **_: object) -> ExtractionResult:
            raise exc

    return _Bedrock


def _settings(mode: str) -> WorkerSettings:
    return WorkerSettings(
        database_url="",
        supabase_url="",
        supabase_service_role_key="",
        provider_mode=mode,  # type: ignore[arg-type]
    )


def _extract_with_bedrock_failing(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> ExtractionResult:
    from procurepilot_extraction_worker import azure_di, bedrock

    monkeypatch.setattr(bedrock, "BedrockExtractionProvider", _bedrock_raising(exc))
    monkeypatch.setattr(azure_di, "AzureDocumentIntelligenceProvider", _Azure)
    monkeypatch.setattr(worker, "_download_storage_object", lambda *_a, **_k: b"%PDF")
    settings = _settings("bedrock")
    return worker._extract_document(settings, document_id=uuid4(), document=_DOCUMENT)


def test_an_aws_error_records_its_error_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    denied = ClientError(
        {"Error": {"Code": "UnrecognizedClientException", "Message": "The token is invalid"}},
        "InvokeModel",
    )
    with caplog.at_level(logging.WARNING, logger=worker.logger.name):
        result = _extract_with_bedrock_failing(monkeypatch, denied)

    assert (result.method, result.fallback_reason) == ("azure_di", "UnrecognizedClientException")
    (record,) = [r for r in caplog.records if "falling back" in r.getMessage()]
    assert record.fallback_reason == "UnrecognizedClientException"


def test_any_other_failure_records_its_class_and_no_document_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A parse error can quote the model's output, which quotes the document: keep it out."""
    with caplog.at_level(logging.DEBUG, logger=worker.logger.name):
        result = _extract_with_bedrock_failing(
            monkeypatch, ValueError(f"unexpected model output: {DOCUMENT_TEXT}")
        )

    assert result.fallback_reason == "ValueError"
    assert DOCUMENT_TEXT not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


def test_azure_di_by_choice_records_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from procurepilot_extraction_worker import azure_di

    monkeypatch.setattr(azure_di, "AzureDocumentIntelligenceProvider", _Azure)
    monkeypatch.setattr(worker, "_download_storage_object", lambda *_a, **_k: b"%PDF")
    result = worker._extract_document(
        _settings("azure_di"), document_id=uuid4(), document=_DOCUMENT
    )
    assert result.fallback_reason is None


class _Cursor:
    def __init__(self, calls: list[tuple[str, tuple[object, ...]]]) -> None:
        self.calls = calls

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def execute(self, sql: str, params: tuple[object, ...]) -> None:
        self.calls.append((sql, params))


class _Connection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def cursor(self) -> _Cursor:
        return _Cursor(self.calls)


def test_the_job_stores_the_fallback_reason() -> None:
    conn = _Connection()
    job_id = uuid4()
    worker._mark_succeeded(conn, job_id, "azure_di", "UnrecognizedClientException")  # type: ignore[arg-type]

    ((sql, params),) = conn.calls
    assert "fallback_reason" in sql
    assert params[0] == "azure_di" and "UnrecognizedClientException" in params and job_id in params


def test_a_rejected_converse_call_keeps_the_aws_code_through_the_provider_wrapper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real provider wraps the AWS error in ExtractionProviderError (review F1)."""
    from unittest.mock import MagicMock, patch

    from procurepilot_extraction_worker import azure_di

    client = MagicMock()
    client.converse.side_effect = ClientError(
        {"Error": {"Code": "UnrecognizedClientException", "Message": "The token is invalid"}},
        "Converse",
    )
    session = MagicMock()
    session.client.return_value = client
    monkeypatch.setattr(azure_di, "AzureDocumentIntelligenceProvider", _Azure)
    monkeypatch.setattr(worker, "_download_storage_object", lambda *_a, **_k: b"%PDF")
    with patch("procurepilot_extraction_worker.bedrock.boto3.Session", return_value=session):
        result = worker._extract_document(
            _settings("bedrock"), document_id=uuid4(), document=_DOCUMENT
        )

    assert result.fallback_reason == "UnrecognizedClientException"


def test_when_azure_fails_too_its_error_does_not_carry_the_bedrock_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job failure log prints the whole exception chain; the Bedrock error can quote the
    document, so the Azure error must not chain to it (review F2)."""
    from procurepilot_extraction_worker import azure_di, bedrock

    class _AzureDown(_Azure):
        def extract(self, **_: object) -> ExtractionResult:
            raise RuntimeError("azure_di is not configured")

    monkeypatch.setattr(
        bedrock, "BedrockExtractionProvider", _bedrock_raising(ValueError(DOCUMENT_TEXT))
    )
    monkeypatch.setattr(azure_di, "AzureDocumentIntelligenceProvider", _AzureDown)
    monkeypatch.setattr(worker, "_download_storage_object", lambda *_a, **_k: b"%PDF")
    with pytest.raises(RuntimeError) as raised:
        worker._extract_document(_settings("bedrock"), document_id=uuid4(), document=_DOCUMENT)

    assert raised.value.__context__ is None and raised.value.__cause__ is None
