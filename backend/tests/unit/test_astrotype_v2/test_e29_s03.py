import pytest

from app.modules.astrotype_v2 import synthesis as s


def test_e29_03_02_pair() -> None:
    claims: dict[str, object] = {
        "Moon:Sun.aspect": "square",
        "Sun:Moon.aspect": "square",
        "Sun:Moon.orb_degrees": 0.0,
        "Moon:Sun.applying": False,
    }
    (link,) = s.self_v3_links(claims)
    assert link.participants == ("Moon", "Sun")
    assert link.orb == 0 and link.applying is False
    assert link == s.self_v3_links(dict(reversed(claims.items())))[0]
    with pytest.raises(ValueError, match="conflict"):
        s.self_v3_links({**claims, "Sun:Moon.aspect": "trine"})


def test_e29_03_03_independence() -> None:
    claims: dict[str, object] = {
        "Sun:Moon.aspect": "square",
        "Moon:Mars.aspect": "trine",
        "Moon.sign": "Leo",
        "element:fire.share": 0.6,
    }
    group = s.self_v3_group(claims, ("Sun:Moon.aspect", "Moon.sign"))
    assert group.support == ("Moon.sign", "Moon:Sun.aspect")
    extended = s.self_v3_group(
        claims, (*group.support, "element:fire.share", "Moon.house"), configurations=(("Moon.sign", "Sun:Moon.aspect"),)
    )
    assert extended.support == group.support
    assert extended.derived == ("element:fire.share",)
    assert extended.configurations == (group.support,)
    assert extended.excluded == (("Moon.house", "not_admitted"),)
    assert len(s.self_v3_group(claims, (*group.support, "Moon:Mars.aspect")).support) == 3
