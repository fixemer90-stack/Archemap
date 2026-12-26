# ruff: noqa: RUF001
"""Self V3 prepublication checks on the migrated S08 socket-only cluster."""

import json

import pytest
from sqlalchemy import select

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import report_assembler as assembly
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.integration.test_e29_s08_worker import Factory, seed
from tests.integration.test_e29_s08_worker import factory as factory
from tests.integration.test_e29_s08_worker import worker_url as worker_url
from tests.unit.test_astrotype_v2.test_e29_s06 import synthesis

Candidate = tuple[m.SelfEditionV3, m.SelfJobV3, ll.AcceptedSelf, list[m.SelfChapterV3]]


@pytest.fixture
async def candidate(factory: Factory) -> Candidate:
    eid, original = await seed(factory)
    jobs = Jobs(factory)
    for key in ("", *reversed(original.plan.keys)):
        token = await jobs.claim(eid, key)
        assert token
        req = await jobs.intent(eid, key, token)
        assert req
        if isinstance(req.source, SelfPacket):
            result: ll.AcceptedSelf | ll.SelfChapter = ll.accept_self(req.source, synthesis(req.source))
        else:
            result = ll.SelfChapter(version="self_chapter_v3", key=key, body=body_for(key))
        assert await jobs.finish(eid, key, token, result)
    async with factory() as db:
        ed = await db.get(m.SelfEditionV3, eid)
        assert ed
        job = (await db.scalars(select(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid))).one()
        accepted = await AstrotypeV2Repository(db).load_self_synthesis(
            user_id=ed.user_id, profile_id=ed.profile_id, edition_id=eid
        )
        assert accepted
        rows = list(
            await db.scalars(
                select(m.SelfChapterV3).where(m.SelfChapterV3.edition_id == eid).order_by(m.SelfChapterV3.created_at)
            )
        )
        assert [row.chapter_key for row in rows] == list(reversed(ed.plan))
        return ed, job, accepted, rows


async def test_e29_09_02_substitution(candidate: Candidate, factory: Factory) -> None:
    ed, job, accepted, rows = candidate
    # The DB enforces unique keys. Corrupt the collection at the assembly boundary.
    action = next(row for row in rows if row.chapter_key == "action")
    wrong = [action if row.chapter_key == "desires" else row for row in rows]
    assert len(wrong) == 10 and all(row.attempt_status == "succeeded" for row in wrong)
    with pytest.raises(ValueError) as err:
        assembly.validate_self_chapters(ed, job, accepted, wrong)
    assert str(err.value) == "self_chapter_set: missing=desires extra=action"
    async with factory() as db:
        assert await db.scalar(select(m.SelfPublicationV3.id).where(m.SelfPublicationV3.edition_id == ed.id)) is None


def test_e29_09_02_lineage(candidate: Candidate) -> None:
    ed, job, accepted, rows = candidate
    assembly.validate_self_chapters(ed, job, accepted, rows)
    row = rows[0]
    for field, value in [
        ("edition_id", job.id),
        ("profile_id", ed.id),
        ("user_id", ed.id),
        ("stage", "synthesis"),
        ("attempt_status", "failed"),
        ("body", " \n\t"),
        ("chapter_key", "sensitive"),
        ("chapter_key", []),
    ]:
        previous = getattr(row, field)
        setattr(row, field, value)
        with pytest.raises(ValueError) as err:
            assembly.validate_self_chapters(ed, job, accepted, rows)
        assert "sensitive" not in str(err.value) and "Synthetic" not in str(err.value)
        setattr(row, field, previous)
    original = row.provenance
    for name in ("snapshot", "plan", "prompt", "model"):
        row.provenance = {**original, name: "wrong"}
        with pytest.raises(ValueError, match="self_chapter_lineage"):
            assembly.validate_self_chapters(ed, job, accepted, rows)
    row.provenance = original
    ed.plan_version = "unknown"
    with pytest.raises(ValueError, match="self_plan"):
        assembly.validate_self_chapters(ed, job, accepted, rows)


def body_for(key: str) -> str:
    if key == "core":
        return "Да."
    return "  " + ("Как вы выбираете?\n" * (1000 if key == "action" else 1)) + f"\nSynthetic {key}.  \n"


async def test_e29_09_03_order(candidate: Candidate, factory: Factory) -> None:
    ed, job, accepted, rows = candidate
    expected = [dict(key=c.topic.key, title=c.topic.title, body=body_for(c.topic.key)) for c in accepted.plan.chapters]
    assert [row.body for row in rows] == [item["body"] for item in reversed(expected)]
    async with factory() as db:
        cached = await db.get(m.SelfChapterV3, rows[0].id)
        assert cached
        cached.provenance.clear()  # stale identity map, not a persisted edit
        payload = await assembly.load_self_payload_v3(
            db, user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id
        )
        assert json.loads(json.dumps(payload)) == {"sections": expected}
        with pytest.raises(ValueError, match="self_assembly_unavailable"):
            await assembly.load_self_payload_v3(db, user_id=job.id, profile_id=ed.profile_id, edition_id=ed.id)
    assert assembly.assemble_self_v3(*candidate) == payload


def test_e29_09_04_contradiction(candidate: Candidate) -> None:
    rows = candidate[-1]
    first, second = rows[:2]
    for planet in ("Венера", "Меркурий"):
        first.body = f"В вашей карте {planet} в Овне."
        second.body = f"У вас {planet} в Рыбах."
        with pytest.raises(ValueError, match=r"^self_fact_conflict$"):
            assembly.assemble_self_v3(*candidate)
        second.body = f"У партнёра {planet} в Рыбах. {planet} не в Рыбах."
        assert assembly.assemble_self_v3(*candidate)["sections"][-2]["body"] == second.body
    first.body = "Вы быстро решаетесь на пробу."
    second.body = "Перед обязательством вы можете долго сомневаться."
    sections = assembly.assemble_self_v3(*candidate)["sections"]
    assert [s["body"] for s in sections[-2:]] == [second.body, first.body]


def test_e29_09_05_duplicate(candidate: Candidate) -> None:
    first, second = candidate[-1][:2]
    first.body = second.body = "Выбор.\n\nВы можете взять паузу."
    with pytest.raises(ValueError, match=r"^self_duplicate_body$"):
        assembly.assemble_self_v3(*candidate)
    for allowed in ("Выбор может быть быстрым.", first.body + " ", first.body.lower()):
        second.body = allowed
        sections = assembly.assemble_self_v3(*candidate)["sections"]
        assert [s["body"] for s in sections[-2:]] == [allowed, first.body]
