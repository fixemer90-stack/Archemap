"""E29-09.10: validate wire responses, not FastAPI's untyped dict annotations."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
import respx
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import update

from app.core.security import create_access_token
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.users.models import User
from tests.integration.test_e29_s04 import owner, snapshot
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_access import legacy
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import admit, generate, setup
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis
from workers.tasks.self_jobs import run_self_job

SPEC = yaml.safe_load((Path(__file__).parents[3] / "contracts/openapi.yaml").read_text(encoding="utf-8"))
ROOT = BASE.removeprefix("/api")
DETAIL = ROOT + "/{report_id}"
STATUS = ROOT + "/generations/{generation_id}"
RETRY = DETAIL + "/regenerate"
PROGRESS = DETAIL + "/progress"
PDF = DETAIL + "/pdf"


def validator(schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator({**schema, "components": SPEC["components"]}, format_checker=FormatChecker())


def check(response: httpx.Response, path: str, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text[:200]
    operation = SPEC["paths"][path][response.request.method.lower()]
    if response.request.content and code < 400:
        validator(operation["requestBody"]["content"]["application/json"]["schema"]).validate(
            json.loads(response.request.content)
        )
    media = response.headers["content-type"].split(";")[0]
    schema = operation["responses"][str(code)]["content"][media]["schema"]
    if media == "application/pdf":
        assert schema == {"type": "string", "format": "binary"} and response.content.startswith(b"%PDF-")
        return {}
    assert media == "application/json"
    payload: dict[str, Any] = response.json()
    validator(schema).validate(payload)
    return payload


def reject(path: str, payload: dict[str, Any], *fields: str | int, extra: dict[str, Any]) -> None:
    mixed = deepcopy(payload)
    target: Any = mixed
    for field in fields:
        target = target[field]
    target.update(extra)
    operation = SPEC["paths"][path]["post" if path == RETRY else "get"]
    code = "202" if path == RETRY else "200"
    schema = operation["responses"][code]["content"]["application/json"]["schema"]
    assert not validator(schema).is_valid(mixed), (path, fields, extra)


@pytest.fixture(autouse=True)
def delay(monkeypatch: pytest.MonkeyPatch) -> Mock:
    queue = Mock(return_value=Mock(id=str(uuid4())))
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", queue)
    return queue


async def test_e29_09_10_legacy(client: httpx.AsyncClient, sessions: Sessions, delay: Mock) -> None:
    uid, pid, rid, gid = await legacy(sessions)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    async with sessions.begin() as db:
        section = {"section_id": "core", "title": "Legacy", "body": "Original."}
        report = await db.get(m.NatalReport, rid)
        assert report is not None
        report.narrative_payload = {"sections": [section]}
        outline = m.ReportOutline(
            chart_id=report.chart_id, section_keys=["core"], outline={"sections": [{"id": "core"}]}
        )
        fact = m.NatalFact(
            chart_id=report.chart_id, fact_type="placement", fact_key="Moon.sign", title="Moon", summary="Leo"
        )
        db.add_all([outline, fact])
        await db.flush()
        db.add(m.NatalFactEvidence(chart_id=report.chart_id, fact_id=fact.id, source_table=m.NatalChart.__tablename__))
        db.add(
            m.ReportSegmentGeneration(
                chart_id=report.chart_id,
                outline_id=outline.id,
                section_key="core",
                status="ready",
                payload={"response": section},
            )
        )
        await db.execute(update(m.NatalReportGeneration).values(status="ready"))
    path = f"{BASE}/{rid}"
    body = {"profile_id": str(pid)}
    assert check(await client.post(BASE, json=body), ROOT, 200)["report_id"] == str(rid)
    delay.assert_not_called()
    queued = check(await client.post(BASE, json={**body, "force": True}), ROOT, 202)
    check(await client.get(queued["links"]["progress"]), STATUS, 200)
    job = check(await client.get(f"{BASE}/generations/{gid}"), STATUS, 200)
    reject(STATUS, job, "links", extra={"narrative_version": "self_v3"})
    reject(STATUS, job, "sections", 0, extra={"key": "desires"})
    progress = check(await client.get(path + "/progress"), PROGRESS, 200)
    reject(PROGRESS, progress, extra={"can_retry": True})
    reject(PROGRESS, progress, "segments", 0, extra={"narrative_version": "self_v3"})
    detail = check(await client.get(path), DETAIL, 200)
    reject(DETAIL, detail, "report", extra={"narrative_version": "self_v3"})
    reject(DETAIL, detail, "report", "deterministic_payload", extra={"facts": [], "limitations": []})
    reject(DETAIL, detail, extra={"facts": [{"body": "Moon", "property": "sign", "value": "Leo"}]})
    reject(DETAIL, detail, "facts", 0, "evidence", 0, "payload", extra={"nested": [{"missing_sections": []}]})
    reject(DETAIL, detail, "report", "narrative_payload", "sections", 0, extra={"body": {"key": "desires"}})
    reject(DETAIL, detail, "segments", 0, "payload", "response", extra={"key": "desires"})
    reject(DETAIL, detail, "report", "narrative_payload", "sections", 0, extra={"key": "desires"})
    reject(DETAIL, detail, "report", "assembled_payload", extra={"nested": [{"narrative_version": "self_v3"}]})
    check(await client.get(path + "/pdf"), PDF, 200)
    retry = check(await client.post(path + "/regenerate"), RETRY, 202)
    reject(RETRY, retry, extra={"retry_id": str(uuid4())})
    check(await client.post(path + "/regenerate", json={"force": True}), RETRY, 202)
    check(await client.post(path + "/regenerate", json={"scope": "failed_only", "generation_id": str(gid)}), RETRY, 409)
    assert delay.call_count == 3


async def test_e29_09_10_v3_retry(client: httpx.AsyncClient, sessions: Sessions) -> None:
    # V3 admission is internal; the public create endpoint still queues V2 only.
    # Verify before admission so the job pins a publishable source for manual retry.
    async with sessions.begin() as db:
        pair = await owner(db)
        await db.execute(update(User).where(User.id == pair[0]).values(is_verified=True))
        source = snapshot(pair)
        source.facts = facts()
        db.add(source)
    packet = self_packet(source.id, source.facts, tuple(source.limitations))
    accepted = ll.accept_self(packet, synthesis(packet))
    eid = await admit(sessions, source, uuid4())
    job = await login(client, sessions, eid)
    path = f"{BASE}/{eid}"
    body = {"scope": "failed_only", "generation_id": str(job.id)}
    headers = {"Idempotency-Key": str(uuid4())}

    async def observe(status: str) -> dict[str, Any]:
        detail = check(await client.get(path), DETAIL, 200)
        progress = check(await client.get(path + "/progress"), PROGRESS, 200)
        generation = check(await client.get(f"{BASE}/generations/{job.id}"), STATUS, 200)
        assert detail["report"]["status"] == progress["status"] == generation["status"] == status
        assert progress == detail["progress"]
        reject(DETAIL, detail, "progress", extra={"segments": []})
        reject(STATUS, generation, extra={"diagnostics": {}})
        reject(PROGRESS, progress, extra={"running_segments": 1})
        return detail

    await observe("deterministic_ready")
    check(await client.get(path + "/pdf"), PDF, 409)
    check(await client.post(path + "/regenerate", json={"force": True}), RETRY, 409)
    invalid = {**body, "force": True}
    check(await client.post(path + "/regenerate", json=invalid, headers=headers), RETRY, 422)
    command = validator(SPEC["paths"][RETRY]["post"]["requestBody"]["content"]["application/json"]["schema"])
    assert not command.is_valid(invalid) and not command.is_valid({"scope": "new_edition"})
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        key = key_of(request)
        if key == "desires":
            attempts += 1
            if attempts == 1:
                return reply(request, accepted, key, "")
            if attempts == 2:
                return httpx.Response(403, json={"error": "private"})
        return reply(request, accepted, key, f"Synthetic {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={})
        await observe("narrative_generating")
        await run_self_job(eid, Jobs(sessions), provider())
        partial = await observe("partial")
        reject(DETAIL, partial, "report", "missing_sections", 0, extra={"body": "draft"})
        reject(DETAIL, partial, "report", "deterministic_payload", "facts", 0, extra={"chart_id": str(uuid4())})
        reject(DETAIL, partial, "report", "narrative_payload", "sections", 0, extra={"section_id": "legacy"})
        check(await client.get(path + "/pdf"), PDF, 409)
        check(await client.post(path + "/regenerate", json=body, headers=headers), RETRY, 409)
        async with sessions.begin() as db:
            await db.execute(
                update(m.SelfJobV3).where(m.SelfJobV3.stop_reason == "provider_auth").values(stop_reason=None)
            )
        assert (await observe("partial"))["progress"]["can_retry"] is True
        check(await client.post(path + "/regenerate", json=body), RETRY, 409)
        receipt = check(await client.post(path + "/regenerate", json=body, headers=headers), RETRY, 202)
        reject(RETRY, receipt, extra={"force": True})
        assert check(await client.post(path + "/regenerate", json=body, headers=headers), RETRY, 202) == receipt


async def test_e29_09_10_published(client: httpx.AsyncClient, sessions: Sessions, delay: Mock) -> None:
    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    job = await login(client, sessions, eid)
    await generate(sessions, eid, accepted)
    detail = check(await client.get(f"{BASE}/{eid}"), DETAIL, 200)
    assert detail["report"]["status"] == "complete"
    check(await client.get(f"{BASE}/{eid}/progress"), PROGRESS, 200)
    check(await client.get(f"{BASE}/generations/{job.id}"), STATUS, 200)
    check(await client.get(f"{BASE}/{eid}/pdf"), PDF, 409)
    check(await client.get(f"{BASE}/{old}/pdf"), PDF, 200)
    check(await client.get(f"{BASE}/{old}"), DETAIL, 200)
    # No implicit upgrade for an old client even with a published V3.
    opened = check(await client.post(BASE, json={"profile_id": str(source.profile_id)}), ROOT, 200)
    assert opened["report_id"] == str(old)
    delay.assert_not_called()
