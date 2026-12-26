from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import segment_inputs as si
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.profiles.models import PersonProfile
from tests.integration.test_e29_s04 import (
    HEAD,
    attempt,
    edition,
    fresh,
    migrate,
    owner,
    snapshot,
)
from tests.integration.test_e29_s04 import (
    private_pg as private_pg,
)
from tests.unit.test_astrotype_v2.test_e29_s06 import capture_wire, facts, synthesis


async def test_e29_06_03_persist(private_pg: dict[str, str]) -> None:
    env = fresh(private_pg, "accepted")
    migrate(env, "head")
    migrate(env, HEAD, down=True)
    migrate(env, "head")
    engine = create_async_engine(env["DATABASE_URL"])
    observed: dict[tuple[bool, str], list[dict[str, str]]] = {}
    for retro, limit in ((False, "local caveat"), (True, "different caveat")):
        async with AsyncSession(engine, expire_on_commit=False) as db:
            uid, pid = await owner(db)
            source = snapshot((uid, pid))
            source.facts = facts(retro)
            db.add(source)
            await db.flush()
            packet = si.self_packet(source.id, source.facts, tuple(source.limitations))
            accepted = ll.accept_self(packet, synthesis(packet, limit))
            ed = edition(source)
            ed.plan = list(accepted.plan.keys)
            ed.plan_version = accepted.plan.version
            db.add(ed)
            await db.flush()
            att = attempt(ed, 1)
            att.stage = "synthesis"
            att.chapter_key = ""
            db.add(att)
            await db.flush()
            scope = dict(user_id=uid, profile_id=pid, edition_id=ed.id)
            r = AstrotypeV2Repository(db)
            await r.save_self_synthesis(**scope, attempt_id=att.id, accepted=accepted)
            await db.commit()
        async with AsyncSession(engine) as db:
            r = AstrotypeV2Repository(db)
            actual = await r.load_self_synthesis(**scope)
            assert actual == accepted and limit in actual.synthesis_json
            assert actual is not None
            for key in (None, "perception", "closeness"):
                messages = await capture_wire(actual, key)
                if key:
                    observed[retro, key] = messages
                    if key == "perception":
                        assert limit in messages[1]["content"]
                    else:
                        assert limit not in messages[1]["content"]
            assert await r.load_self_synthesis(**(scope | {"user_id": uuid4()})) is None
            original = await r.load_self_edition(**scope)
            assert original and original.facts == facts(retro)
            assert await r.get_self_publication(user_id=uid, profile_id=pid) is None
            assert await db.scalar(select(m.SelfChapterV3.id)) is None
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await db.execute(update(m.SelfSynthesisV3).values(scope="bad"))
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await r.save_self_synthesis(**scope, attempt_id=att.id, accepted=accepted)
    assert observed[False, "closeness"] == observed[True, "closeness"]
    assert observed[False, "perception"] != observed[True, "perception"]
    assert "Refusing lossy downgrade" in migrate(env, HEAD, down=True, fail=True)
    async with AsyncSession(engine) as db:
        assert await AstrotypeV2Repository(db).load_self_synthesis(**scope) == accepted
        await db.execute(delete(PersonProfile).where(PersonProfile.id == pid))
        await db.commit()
        assert await db.scalar(select(m.SelfSynthesisV3.id).where(m.SelfSynthesisV3.profile_id == pid)) is None
        assert await db.scalar(select(m.SelfSynthesisV3.id)) is not None
    await engine.dispose()
