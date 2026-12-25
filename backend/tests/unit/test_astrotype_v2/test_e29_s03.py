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


@pytest.mark.parametrize(
    ("orb", "reason"),
    [
        (6.99, "within"),
        (7, "boundary"),
        (7.01, "outside_orb"),
        (-1, "invalid_orb"),
        (float("nan"), "invalid_orb"),
        (None, "unknown"),
    ],
)
def test_e29_03_04_orb(orb: float | None, reason: str) -> None:
    key = "Moon:Sun.aspect"
    claims: dict[str, object] = {key: "square"}
    if orb is not None:
        claims["Moon:Sun.orb_degrees"] = orb
    group = s.self_v3_group(claims, (key,))
    if reason in ("invalid_orb", "outside_orb"):
        assert group.excluded == ((key, reason),) and not group.support and not group.links
    else:
        assert group.links[0].reason == reason and group.support == (key,)


def test_e29_03_05_counter() -> None:
    support = ("Moon:Sun.aspect",)
    key = "Mars:Moon.aspect"
    claims: dict[str, object] = {support[0]: "trine", key: "square"}
    group = s.self_v3_group(claims, support, counter=(key, "Moon:Mars.aspect"))
    assert group.counter == (key,) and group.independent == 1 and len(group.links) == 2
    assert group == s.self_v3_group(claims, support, counter=(key,))
    del claims[key]
    neutral = s.self_v3_group(claims, support, counter=(key,))
    assert not neutral.counter and neutral.support == support
    assert not s.self_v3_group(claims, support).counter
    with pytest.raises(ValueError, match="overlap"):
        s.self_v3_group(claims, support, counter=("Sun:Moon.aspect",))
