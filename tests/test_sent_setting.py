"""The next change to a setting is built on the one just sent, until the reading has caught up."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("sent_setting", ROOT / "sent_setting.py")
sent_setting = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sent_setting)


def test_the_reading_decides_once_it_has_caught_up_or_after_two_minutes(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(sent_setting.time, "monotonic", lambda: now[0])
    setting = sent_setting.SentSetting()
    assert setting.latest("old") == "old"
    setting.sent("first", "old")
    setting.sent("second", "old")
    assert [setting.latest(r) for r in ("old", "first", "second")] == ["second"] * 3
    assert setting.latest("changed in the app") == "changed in the app"

    setting.sent("third", "changed in the app")
    assert setting.latest("old") == "old"  # no longer something this replaced
    now[0] = sent_setting.KEEP_SECONDS
    assert setting.latest("changed in the app") == "changed in the app"
