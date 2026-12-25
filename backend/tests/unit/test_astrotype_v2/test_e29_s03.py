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
