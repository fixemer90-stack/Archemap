"""E29 checks at the Self V2 provider boundary. Never send real HTTP."""

import json
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest

from app.modules.astrotype_v2 import api_runtime, models, router
from app.modules.astrotype_v2.outline import SECTION_ORDER
from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2
from app.modules.astrotype_v2.segment_errors import segment_failure
from app.modules.llm.exceptions import LLMInvalidResponseError, LLMTimeoutError
from app.modules.llm.providers.deepseek import DeepSeekProvider


def _provider() -> DeepSeekProvider:
    return DeepSeekProvider(api_key="offline", model="offline", timeout_seconds=1, max_retries=0)


def _response(content: str, reason: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}, "finish_reason": reason}]}


def test_e29_01_02_stop_and_length_are_not_equivalent() -> None:
    provider = _provider()
    valid = ReportSegmentOutputV2(
        section_id="core_pattern", title="Test", body="Short.", covered_theme_ids=["a"], evidence_ids=["b"]
    ).model_dump_json()
    assert provider._parse_response(_response(valid, "stop"), ReportSegmentOutputV2).body == "Short."
    with pytest.raises(LLMInvalidResponseError) as truncated:
        provider._parse_response(_response(valid, "length"), ReportSegmentOutputV2)
    assert truncated.value.code == "llm_truncated_response"
    with pytest.raises(LLMInvalidResponseError) as invalid:
        provider._parse_response(_response("{", "stop"), ReportSegmentOutputV2)
    assert invalid.value.code == "llm_invalid_json"


@pytest.mark.asyncio
async def test_e29_01_02_transport_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def timeout(self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(httpx.AsyncClient, "send", timeout)
    input_stub: Any = ReportSegmentOutputV2(
        section_id="core_pattern", title="Test", body="Short.", covered_theme_ids=[], evidence_ids=[]
    )
    with pytest.raises(LLMTimeoutError) as failure:
        await _provider().generate_structured(
            prompt="offline", narrative_input=input_stub, schema=ReportSegmentOutputV2
        )
    assert failure.value.code == "llm_timeout"


@pytest.mark.parametrize("content", ['{"body":"SELF_PRIVATE_29', "```json\nSELF_PRIVATE_29\n```"])
def test_e29_01_03_invalid_json_is_private(content: str, caplog: pytest.LogCaptureFixture) -> None:
    response = _response(content, "stop")
    response["usage"] = {"extra": "SELF_PRIVATE_29"}
    with pytest.raises(LLMInvalidResponseError) as failure:
        _provider()._parse_response(response, ReportSegmentOutputV2)
    assert failure.value.code == "llm_invalid_json"
    assert "SELF_PRIVATE_29" not in str(failure.value)
    assert failure.value.__cause__ is None
    assert failure.value.__context__ is None
    assert "SELF_PRIVATE_29" not in caplog.text


PRIVATE = "SELF_PRIVATE_29"


@pytest.mark.parametrize(
    ("reason", "code", "stage"),
    [
        ("llm_invalid_json", "llm_invalid_json", "parse"),
        ("llm_truncated_response", "llm_truncated_response", "completion"),
        (PRIVATE, "provider_failed", "provider"),
    ],
)
def test_e29_01_04_historical_failure(reason: str, code: str, stage: str) -> None:
    assert segment_failure("failed_provider", reason) == {"stage": stage, "code": code}


PUBLIC = "Control paragraph for the reader."


async def test_e29_01_05_history_reads_do_not_republish_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    chart = UUID(int=29)
    unsafe = {"error": {"message": PRIVATE}, "diagnostics": {"deep": [PRIVATE]}}
    report = models.NatalReport(
        id=UUID(int=30),
        chart_id=chart,
        status="partial",
        version=2,
        narrative_payload={
            "sections": [{"section_id": "core_pattern", "body": PUBLIC}],
            "segment_diagnostics": [
                {
                    "section_key": "perception_and_mind",
                    "status": "failed_provider",
                    "error": PRIVATE,
                    "diagnostics": unsafe,
                }
            ],
        },
        assembled_payload={"nested": [unsafe]},
        deterministic_payload={"diagnostics": unsafe},
    )
    outline = models.ReportOutline(
        id=UUID(int=31),
        chart_id=chart,
        section_keys=SECTION_ORDER[:2],
        outline={"sections": [{"id": k} for k in SECTION_ORDER[:2]]},
    )
    ready = models.ReportSegmentGeneration(
        section_key="core_pattern", status="ready", payload={"response": {"body": PUBLIC, **unsafe}, "request": unsafe}
    )
    failed = models.ReportSegmentGeneration(
        section_key="perception_and_mind",
        status="failed_provider",
        error=PRIVATE,
        payload={"error": unsafe, "response": {"body": PRIVATE}},
    )
    job = models.NatalReportGeneration(
        generation_id=UUID(int=32),
        profile_id=UUID(int=33),
        status="partial",
        diagnostics={"stage": "segments", "error_code": PRIVATE, **unsafe},
    )
    segments = [ready, failed]
    source = [
        report.narrative_payload,
        report.assembled_payload,
        report.deterministic_payload,
        ready.payload,
        failed.payload,
        failed.error,
        job.diagnostics,
    ]
    before = deepcopy(source)
    full = api_runtime.build_report_read_payload_v2(
        report=report, outline=outline, segments=segments, infographic=None, facts=[]
    )
    progress = api_runtime.build_report_progress_v2(report=report, outline=outline, segments=segments)
    generation = api_runtime.build_generation_status_payload(
        generation=job, report=report, outline=outline, segments=segments
    )
    repo = AsyncMock()
    repo.get_outline_for_chart.return_value = outline
    repo.list_segments_for_outline.return_value = segments
    monkeypatch.setattr(router, "AstrotypeV2Repository", lambda db: repo)
    monkeypatch.setattr(router, "_load_basic_report_for_user", AsyncMock(return_value=report))
    db = AsyncMock()
    rows = await router.get_v2_report_segments(report.id, db, UUID(int=34))
    for result in (full, progress, generation, rows):
        assert PRIVATE not in json.dumps(result)
    assert full["report"]["narrative_payload"]["sections"][0]["body"] == PUBLIC
    assert rows[0]["payload"]["response"]["body"] == PUBLIC
    assert rows[1]["error"] == "provider_failed"
    assert progress["segments"][1]["error"] == generation["sections"][1]["error"] == "provider_failed"
    assert generation["diagnostics"] == {"stage": "segments"}
    assert before == [
        report.narrative_payload,
        report.assembled_payload,
        report.deterministic_payload,
        ready.payload,
        failed.payload,
        failed.error,
        job.diagnostics,
    ]
    db.commit.assert_not_awaited()
    db.flush.assert_not_awaited()


def test_e29_01_06_historical_pdf_omits_diagnostics() -> None:
    from io import BytesIO

    from pypdf import PdfReader

    from app.modules.astrotype_v2.pdf import generate_v2_report_pdf
    from app.modules.astrotype_v2.qa_smoke import build_smoke_report_bundle_v2

    report = build_smoke_report_bundle_v2()["report_payload"]["report"]
    narrative = report["narrative_payload"]
    narrative["sections"][0]["body"] = PUBLIC
    diagnostic = {"error": "preview=" + PRIVATE, "nested": {"message": PRIVATE}}
    narrative["segment_diagnostics"] = [diagnostic]
    narrative["sections"][0]["diagnostics"] = diagnostic
    report["assembled_payload"]["reader_view"]["diagnostics"] = diagnostic
    before = deepcopy(report)
    pdf = PdfReader(BytesIO(generate_v2_report_pdf(report_payload=report)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    assert PUBLIC in text
    assert PRIVATE not in text.replace(" ", "")
    assert report == before
