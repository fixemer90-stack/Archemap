import json

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08_fence import Factory, seed
from tests.integration.test_e29_s08_fence import factory as factory
from tests.integration.test_e29_s08_fence import private_pg as private_pg
from tests.integration.test_e29_s08_fence import url as url
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait


async def test_e30_resume_portrait(factory: Factory) -> None:
    revision = "self_chapter_v3_portrait"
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
