"""E29 checks at the Self V2 provider boundary. Never send real HTTP."""

import json
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import JSON, MetaData, Table, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from app.modules.astrotype_v2 import api_runtime, models, router
from app.modules.astrotype_v2.fact_extractor import build_placement_fact_rows
from app.modules.astrotype_v2.llm_segments import StructuredSegmentProviderAdapter, build_segment_prompt
from app.modules.astrotype_v2.models import NatalPlanetPosition
from app.modules.astrotype_v2.outline import SECTION_ORDER, build_report_outline_v2
from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2, SectionRenderInputV2
from app.modules.astrotype_v2.segment_inputs import build_section_render_inputs_v2
from app.modules.astrotype_v2.synthesis import build_natal_synthesis_row
from app.modules.llm.exceptions import LLMInvalidResponseError, LLMTimeoutError
from app.modules.llm.providers.deepseek import DeepSeekProvider
from workers.tasks.astrotype_v2 import _generate_llm_segment_safely, _synthesis_contract


class CapturedRequestError(Exception):
    """Stop before the transport sends a byte."""


def _provider() -> DeepSeekProvider:
    return DeepSeekProvider(api_key="offline", model="offline", timeout_seconds=1, max_retries=0)


@pytest.mark.asyncio
async def test_e29_01_01_v2_mercury_wire_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Characterization on a42864d, not a requirement for V3."""
    chart_id = UUID(int=29)
    adapter = StructuredSegmentProviderAdapter(provider=_provider(), provider_name="deepseek", model_name="offline")
    messages: list[list[dict[str, str]]] = []

    async def capture(self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        messages.append(json.loads(request.content)["messages"])
        raise CapturedRequestError

    monkeypatch.setattr(httpx.AsyncClient, "send", capture)

    async def snapshot(retrograde: bool, sign: str = "Taurus") -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        positions = [
            NatalPlanetPosition(
                chart_id=chart_id,
                body=body,
                longitude=75.25 if body == "Mercury" and sign == "Gemini" else 45.25,
                sign=sign if body == "Mercury" else "Taurus",
                sign_degree=15.25,
                house_number=10,
                retrograde=body == "Mercury" and retrograde,
            )
            for body in ("Sun", "Mercury", "Moon", "Mars", "Venus", "Jupiter")
        ]
        facts, _ = build_placement_fact_rows(chart_id=chart_id, positions=positions)
        row = build_natal_synthesis_row(chart_id=chart_id, facts=facts, facts_version="v2.0")
        synthesis = _synthesis_contract(chart_id, row)
        sections = build_section_render_inputs_v2(
            outline=build_report_outline_v2(synthesis=synthesis), synthesis=synthesis
        )
        assert len(sections) == 6
        assert [x.section_id for x in sections] == SECTION_ORDER
        wire = {}
        for section in sections:
            messages.clear()
            with pytest.raises(CapturedRequestError):
                await adapter.generate_segment(prompt=build_segment_prompt(section), section_input=section)
            (pair,) = messages
            assert [m["role"] for m in pair] == ["system", "user"]
            assert json.loads(pair[1]["content"])["section_id"] == section.section_id
            wire[section.section_id] = pair
        return {f.payload["body"]: f.payload for f in facts}, row.payload, wire

    direct, first, original = await snapshot(False)
    retro, second, changed = await snapshot(True)
    assert direct["Mercury"]["retrograde"] is False
    assert retro == {**direct, "Mercury": {**direct["Mercury"], "retrograde": True}}
    assert first == second
    assert original == changed
    _, _, control = await snapshot(False, "Gemini")
    assert original["perception_and_mind"] != control["perception_and_mind"]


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
        ("stop", "llm_invalid_json", "parse"),
        ("length", "llm_truncated_response", "completion"),
        ("unknown", "provider_failed", "provider"),
    ],
)
async def test_e29_01_04_committed_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, reason: str, code: str, stage: str
) -> None:
    async def send(self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        if reason == "unknown":
            raise LLMInvalidResponseError(str({"nested": {"preview": PRIVATE}}), code=PRIVATE)
        return httpx.Response(200, request=request, json=_response('{"body":"' + PRIVATE, reason))

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    section = SectionRenderInputV2(
        chart_id=UUID(int=29),
        source_version="v2.0",
        section_id="core_pattern",
        section_title="Test",
        section_purpose="offline",
        owned_themes=[],
        reference_themes=[],
        forbidden_theme_ids=[],
        evidence_ids=[],
        already_explained={},
        style_contract={},
        depth_contract={},
        continuation_policy={},
    )
    adapter = StructuredSegmentProviderAdapter(provider=_provider(), provider_name="deepseek", model_name="offline")
    row = await _generate_llm_segment_safely(provider=adapter, section_input=section, outline_id=UUID(int=30))
    # Exercise the actual ORM bind and result processors in an isolated single-table database.
    engine = create_engine("sqlite://")
    table = Table(models.ReportSegmentGeneration.__tablename__, models.ReportSegmentGeneration.metadata).to_metadata(
        MetaData()
    )
    table.c.payload.type = JSON()
    with engine.begin() as conn:
        conn.execute(CreateTable(table, include_foreign_key_constraints=[]))
    with Session(engine, expire_on_commit=False) as session:
        session.add(row)
        session.commit()
    with Session(engine) as reader:
        saved = reader.get(models.ReportSegmentGeneration, row.id)
        assert saved is not None and saved.status == "failed_provider"
        assert PRIVATE not in json.dumps([saved.error, saved.payload]) + caplog.text
        assert saved.error == code
        assert saved.payload["error"] == {"stage": stage, "code": code}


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
