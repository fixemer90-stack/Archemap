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


def test_e29_03_06_order() -> None:
    first = "Moon:Sun.aspect"
    second = "Mars:Moon.aspect"
    claims: dict[str, object] = {
        first: "sextile",
        second: "square",
        "Moon:Sun.orb_degrees": 3,
        "Mars:Moon.orb_degrees": 3.5,
        "Moon.sign": "Leo",
        "Moon.house": 4,
    }

    def leaders(data: dict[str, object], extra: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
        a = s.self_v3_group(data, (first,))
        b = s.self_v3_group(data, (second, *extra))
        assert b.independent == (0 if data.get("Mars:Moon.orb_degrees") == 7.01 else 1) + bool(extra)
        return {g.support for g in s.leading_self_v3({"a": a, "b": b}).values()}

    assert leaders(claims) == {(first,), (second,)}
    a = s.self_v3_group(claims, (first,))
    b = s.self_v3_group(claims, (second,))
    assert s.leading_self_v3({"x": b, "z": a}) == {"z": a, "x": b}
    other = {**dict(reversed(claims.items())), "Moon:Sun.orb_degrees": 0.01}
    assert leaders(other) == {(first,)}
    assert leaders(other, ("Moon.sign", "Moon.house")) == {(second, "Moon.house", "Moon.sign")}
    assert leaders({**claims, "Mars:Moon.orb_degrees": 7.01}) == {(first,)}
    assert s.leading_self_v3({"empty": s.self_v3_group({}, ())}) == {}
    del claims["Mars:Moon.orb_degrees"]
    assert leaders(claims) == {(first,), (second,)}


def test_e29_03_06_from_s02() -> None:
    from app.chart_engine.types import PlanetPosition
    from app.modules.astrotype_v2.interval_claims import aspects, properties

    def chart(angle: float) -> dict[str, object]:
        points = [
            PlanetPosition(name, lon, 0, 0, "Aries", 0) for name, lon in (("Moon", 0), ("Sun", 61), ("Mars", angle))
        ]
        return properties(points) | aspects(points)

    before = chart(122)
    after = chart(120)
    assert s.leading_self_v3(s.self_v3_by_participant(before, "Moon")).keys() == {"sextile"}
    assert s.leading_self_v3(s.self_v3_by_participant(after, "Moon")).keys() == {"trine"}
    assert s.self_v3_by_participant(after, "Mars")["trine"].links[0].orb == 0
    assert s.self_v3_by_participant(after, "Moon") == s.self_v3_by_participant(dict(reversed(after.items())), "Moon")


def test_e29_03_06_missing_properties_cannot_win() -> None:
    claims: dict[str, object] = {"Moon.sign": "Leo", "Moon:Sun.aspect": "square", "Mars:Moon.aspect": "trine"}
    reliable = s.self_v3_group(claims, ("Moon.sign", "Moon:Sun.aspect"), counter=("Mars:Moon.aspect",))
    speculative = s.self_v3_group(
        claims,
        ("Moon.house", "Sun.sign_degree", "Moon.sign", "Sun:Venus.aspect"),
        configurations=(("Moon.house", "Moon.sign"),),
    )
    assert reliable.counter == ("Mars:Moon.aspect",) and reliable.relative_orb is None
    assert not speculative.configurations and speculative.independent == 1
    assert len(speculative.excluded) == 3
    assert s.leading_self_v3({"new": speculative, "old": reliable}) == {"old": reliable}
