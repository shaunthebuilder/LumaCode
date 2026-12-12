import json

import pytest

from lumacode import config
from lumacode.office import theme

TEXT = ("ink", "soft", "muted", "accent", "positive", "negative", "info", "gold")


@pytest.mark.parametrize("name", theme.PRIMARY)
def test_text_roles_are_readable(name):
    t = theme.get(name)
    low = [(r, s, round(theme.contrast(t[r], t[s]), 2)) for r in TEXT for s in ("bg", "card", "panel")
           if theme.contrast(t[r], t[s]) < 4.5]
    low += [(r, "dark", round(theme.contrast(t[r], t["dark"]), 2)) for r in ("on_dark", "on_dark_muted", "dark_accent")
            if theme.contrast(t[r], t["dark"]) < 4.5]
    low += [(r, "tint_" + r, round(theme.contrast(t[r], t["tint_" + r]), 2)) for r in
            ("accent", "positive", "negative", "info", "gold") if theme.contrast(t[r], t["tint_" + r]) < 4.5]
    assert not low


def test_every_theme_has_every_role():
    for n in theme.THEMES:
        assert set(theme.THEMES["blue"]) == set(theme.THEMES[n]), n
    assert theme.DEFAULT == "blue"


def test_fonts_can_be_set_on_this_machine_only(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    assert theme.get("blue")["fonts"]["head"] == "Arial"
    (tmp_path / "settings.json").write_text(json.dumps({"office_fonts": {"blue": {"head": "House Sans", "x": 1}}}))
    assert theme.get("blue")["fonts"] == {"head": "House Sans", "body": "Arial", "num": "Arial"}
    assert "House Sans" in theme.house_fonts()
    assert theme.get("warm")["fonts"]["head"] == "Georgia"
