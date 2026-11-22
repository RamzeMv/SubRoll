import pytest

from circlebot.styles import DEFAULTS, StyleSettings, keyboard


def test_choices_survive_restart_and_are_private(tmp_path):
    path = tmp_path / "prefs.sqlite3"
    settings = StyleSettings(path)
    settings.set(1, "position", "right")
    settings.set(1, "emoji", "off")
    settings.set(1, "color", "yellow")
    assert StyleSettings(path).get(1) == {**DEFAULTS, "position": "right", "emoji": False, "color": "yellow"}
    assert settings.get(2) == DEFAULTS
    with pytest.raises(ValueError):
        settings.set(1, "font", "unknown")
    selected = [b.callback_data for row in keyboard(settings.get(1)).inline_keyboard
                for b in row if b.text.startswith("✓")]
    assert set(selected) == {"style:position:right", "style:emoji:off", "style:color:yellow", "style:font:sans"}
