from app.modules.astrotype_v2.pdf import _expert_chapters


def test_print_emphasis() -> None:
    data = dict(
        blocks=[
            dict(id=1, kind="list", text="- **Пример.** <b>текст</b>\n- *Важно* и `**код**`"),
            dict(id=2, kind="hr", text="---"),
            dict(id=3, kind="code", text="**код**"),
        ],
        outline=dict(introduction=[1, 2, 3], chapters=[]),
    )
    assert (
        _expert_chapters(data)
        == "<p>- <strong>Пример.</strong> &lt;b&gt;текст&lt;/b&gt;\n- <em>Важно</em> и `**код**`</p><hr><p>**код**</p>"
    )
