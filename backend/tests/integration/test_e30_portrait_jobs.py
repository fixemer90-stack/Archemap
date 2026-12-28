import json
from uuid import uuid4

import pytest
import respx
from sqlalchemy import select

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.llm.providers.deepseek import DeepSeekProvider
from tests.integration.test_e29_s08_fence import Factory, seed
from tests.integration.test_e29_s08_fence import factory as factory
from tests.integration.test_e29_s08_fence import private_pg as private_pg
from tests.integration.test_e29_s08_fence import url as url
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait


@pytest.mark.parametrize("revision", ["self_chapter_v3_portrait", "self_chapter_v3_portrait2"])
async def test_e30_resume_portrait(factory: Factory, revision: str) -> None:
    eid = await seed(factory, prompt=revision)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket) and req.chapter_prompt == revision
    raw = portrait(req.source)
    accepted = ll.accept_self(req.source, raw, prompt=revision)
    assert await jobs.finish(eid, "", token, accepted)
    for key in accepted.plan.keys:
        jobs = Jobs(factory)
        lease = await jobs.claim(eid, key)
        assert lease
        chapter = await jobs.intent(eid, key, lease)
        assert chapter and chapter.source == accepted and chapter.chapter_prompt == revision
        assert json.loads(chapter.messages()[1]["content"])["chapter_plan"] == raw["chapter_plan"]
        if key == "potential":
            assert await jobs.fail(eid, key, lease, unknown=False, code="wrong_version")
            resumed = Jobs(factory)
            assert not await resumed.claim(eid, "core", automatic=True)
            retry = await resumed.claim(eid, key, automatic=True)
            assert retry and retry != lease
            second = await resumed.intent(eid, key, retry)
            assert second and second.messages() == chapter.messages()
        else:
            assert await jobs.finish(eid, key, lease, ll.SelfChapter(version="self_chapter_v3", key=key, body="Текст."))


async def test_editor_after_final_chapter(factory: Factory) -> None:
    revision = "self_chapter_v3_portrait"
    eid = await seed(factory, prompt=revision)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket)
    accepted = ll.accept_self(req.source, portrait(req.source), prompt=revision)
    assert await jobs.finish(eid, "", token, accepted)
    async with factory() as db:
        edition = await db.get(m.SelfEditionV3, eid)
        assert edition
        scope = dict(edition_id=eid, user_id=edition.user_id, profile_id=edition.profile_id)
    bodies = {k: f"Возможно, вам хочется тишины. Вариант {i}." for i, k in enumerate(accepted.plan.keys)}

    async def finish(key: str) -> None:
        lease = await jobs.claim(eid, key)
        assert lease and await jobs.intent(eid, key, lease)
        assert await jobs.finish(eid, key, lease, ll.SelfChapter(version="self_chapter_v3", key=key, body=bodies[key]))

    for key in reversed(accepted.plan.keys[:-1]):
        await finish(key)
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    reply = {"version": "self_edit_v1", "changes": [dict(key="action", before="тишины", after="времени")]}
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post("https://api.deepseek.com/chat/completions").respond(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}
        )
        async with factory() as db:
            with pytest.raises(ValueError, match="self_chapter_set"):
                await ed.load_manuscript(db, **scope)
        assert not route.called
        await finish("potential")
        async with factory() as db:
            with pytest.raises(ValueError):
                await ed.load_manuscript(db, **(scope | {"user_id": uuid4()}))
            source = await ed.load_manuscript(db, **scope)
        decision = await ed.review(provider, source, limit_bytes=100000)
        assert route.call_count == 1
        data = json.loads(json.loads(route.calls[0].request.content)["messages"][1]["content"])
        assert [(c["key"], c["body"]) for c in data["chapters"]] == list(bodies.items())
    assert dict(decision.bodies)["action"] == bodies["action"].replace("тишины", "времени")
    async with factory() as db:
        assert await ed.load_manuscript(db, **scope) == source
        assert not await db.scalar(select(m.SelfPublicationV3).filter_by(edition_id=eid))


async def test_unknown_clock_context_after_restart(factory: Factory) -> None:
    from datetime import date

    from app.modules.astrotype_v2.outline import SELF_V3
    from app.modules.astrotype_v2.repository import AstrotypeV2Repository
    from app.modules.astrotype_v2.self_admission import _calculate
    from app.modules.profiles.models import PersonProfile
    from tests.integration.test_e29_s04 import owner
    from tests.integration.test_e29_s08_worker import POLICY

    prompt = "self_chapter_v3_portrait"
    async with factory.begin() as db:
        uid, pid = await owner(db)
        profile = await db.get(PersonProfile, pid)
        assert profile
        profile.birth_date = date(2000, 1, 2)
        profile.birth_time = None
        profile.birth_time_accuracy = "unknown"
        profile.birth_place = "PRIVATE_CITY"
        profile.latitude, profile.longitude = 52.0, 12.0
        await db.flush()
        await db.refresh(profile)
        source = _calculate(profile)
        db.add(source)
        await db.flush()
        eid = await AstrotypeV2Repository(db).admit_self_job(
            user_id=uid,
            profile_id=pid,
            snapshot_id=source.id,
            request_id=uuid4(),
            quota=1,
            policy={**POLICY, "prompt": prompt},
        )
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket)
    packet = req.source
    refs = {v: k for k, v in packet.refs.items()}
    assert "Moon.sign" not in refs and "Moon.retrograde" in refs and not any(k.endswith(".house") for k in refs)
    assert {("Moon", "house"), ("Moon", "sign")} <= set(packet.limits)
    raw = dict(
        version="self_portrait_v1",
        portrait="A possible interpretation.",
        threads=[
            dict(
                id="a",
                idea="Choice",
                supports=[refs["Sun.sign"], refs["Mars.sign"]],
                counterpoints=[refs["Mercury.sign"]],
                limits="Conditional",
            )
        ],
        chapter_plan=[dict(key=t.key, idea=f"Angle {t.key}", threads=["a"]) for t in SELF_V3],
    )
    accepted = ll.accept_self(packet, raw, prompt=prompt)
    assert await jobs.finish(eid, "", token, accepted)
    for key in accepted.plan.keys:
        lease = await jobs.claim(eid, key)
        assert lease
        chapter = await jobs.intent(eid, key, lease)
        assert chapter and chapter.source == accepted
        messages = chapter.messages()
        data = json.loads(messages[1]["content"])
        assert data["facts"] == [dict(json.loads(row), ref=f"f{i}") for i, (_, row) in enumerate(packet.rows, 1)]
        assert data["limits"] == packet.payload()["limits"]
        assert all(
            str(secret) not in str(messages)
            for secret in (uid, pid, eid, source.id, "PRIVATE_CITY", "2000-01-02", packet.scope)
        )
        if key != "potential":
            assert await jobs.finish(
                eid, key, lease, ll.SelfChapter(version="self_chapter_v3", key=key, body=f"Text {key}.")
            )
        else:
            assert await jobs.fail(eid, key, lease, unknown=False, code="wrong_version")
            restarted = Jobs(factory)
            assert (await restarted.prepare(eid))[1] == ("potential",)
            retry = await restarted.claim(eid, key, automatic=True)
            assert retry
            again = await restarted.intent(eid, key, retry)
            assert again and again.messages() == messages
