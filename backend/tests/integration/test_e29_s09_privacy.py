"""Historical Self V2: projections hide inline references without writing back."""

from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from pypdf import PdfReader

from app.core.security import create_access_token
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.pdf import render_v2_report_html
from app.modules.astrotype_v2.segment_validation import public_legacy_prose
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_access import legacy

_V2_KEYS = (
    "placement:sun:aries:house_1",
    "placement:north_node:leo:no_house",
    "planet_position:Moon",
    "planet_position:North Node",
    "aspect:sun:moon:opposition",
    "aspect:Sun:Moon:opposition",
    "aspect:North Node:Chiron:trine",
    "aspect:moon:north_node:square",
    "balance:element:fire",
    "balance:modality:fixed",
    "balance:house:12",
    "pattern:emphasis_house_12",
    "fact:aspect:sun:moon:square",
    "Venus.sign",
    "Chiron.house",
    "Lilith.retrograde",
    "North Node.sign_degree",
    "MC.longitude",
    "Moon:Sun.aspect",
    "Moon:North Node.orb_degrees",
    "Chiron:Lilith.applying",
    "element.population",
    "house:12.members",
    "element:fire.share",
    "modality:fixed.emphasis",
)


@pytest.mark.parametrize("key", _V2_KEYS)
def test_legacy_prose_redacts_only_the_complete_key(key: str) -> None:
    safe = "Луна (Moon), North Node. Аспект: тригон."
    assert public_legacy_prose(f"{safe} ({key}), далее.") == f"{safe} (…), далее."


def test_render_stored_payload_directly() -> None:
    safe = "Ключ: тригон. F1."
    section = {"title": "Луна [f5]", "body": f"{safe} Moon:Sun.aspect element:fire.share aspect:moon:sun:trine"}
    rendered = render_v2_report_html(report_payload={"narrative_payload": {"sections": [section]}})
    assert safe in rendered and "Луна" in rendered
    for ref in ("[f5]", "Moon:Sun.aspect", "element:fire.share", "aspect:moon:sun:trine"):
        assert ref not in rendered


@pytest.mark.parametrize("suffix", ["", "/segments", "/pdf"])
async def test_legacy_inline_references(client: httpx.AsyncClient, sessions: Sessions, suffix: str) -> None:
    uid, _, rid, _ = await legacy(sessions)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    safe = "Ключ: Луна и Венера, тригон. F1."
    refs = ["[f1]", "a03fbdab93124567_2", *_V2_KEYS, "profile_id=47652", str(uuid4())]
    section = {
        "section_id": "core",
        "title": "Портрет self_chapter_v3",
        "body": safe + " " + " ".join(refs) + " Конец.",
        "reader_display": {"subtitle": "Мысли [f2]", "aside_bullets": ["Луна [f3]"]},
    }
    narrative = {"sections": [section]}
    async with sessions.begin() as db:
        report = await db.get(m.NatalReport, rid)
        assert report is not None
        chart_id = report.chart_id
        assembled = {"chart_id": str(chart_id), "reader_view": {"hero": {"title": "Начало [f4]"}}}
        report.narrative_payload = narrative
        report.assembled_payload = assembled
        outline = m.ReportOutline(chart_id=chart_id, section_keys=["core"], outline={"sections": [{"id": "core"}]})
        db.add(outline)
        await db.flush()
        segment = m.ReportSegmentGeneration(
            chart_id=chart_id, outline_id=outline.id, section_key="core", status="ready", payload={"response": section}
        )
        db.add(segment)
        await db.flush()
        sid = segment.id

    response = await client.get(f"/api/v1/astrotype-v2/reports/{rid}{suffix}")
    assert response.status_code == 200
    if suffix == "/pdf":
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    else:
        text = response.text
        if not suffix:
            data = response.json()
            assert data["report"]["assembled_payload"]["chart_id"] == str(chart_id)
            assert safe in data["segments"][0]["payload"]["response"]["body"]
    assert safe in text and "Конец." in text and "Портрет" in text
    for marker in [*refs, "self_chapter_v3", "sun:aries", "47652", "[f2]", "[f3]", "[f4]"]:
        assert marker not in text

    async with sessions() as db:
        stored = await db.get(m.NatalReport, rid)
        original = await db.get(m.ReportSegmentGeneration, sid)
        assert stored is not None and stored.narrative_payload == narrative and stored.assembled_payload == assembled
        assert original is not None and original.payload == {"response": section}
