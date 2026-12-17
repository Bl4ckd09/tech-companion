from __future__ import annotations

import json
from io import BytesIO

from PIL import Image

from app.android import cli
from app.android.adb import AdbError
from app.android.jev import fit_png, play, verdict


def _png(width: int, height: int) -> bytes:
    image = Image.new("RGB", (width, height), "white")
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_fit_png_stays_inside_jev_limits():
    fitted = Image.open(BytesIO(fit_png(_png(1080, 2400))))
    assert max(fitted.size) <= 1568
    assert min(fitted.size) >= 280


def test_verdict_tap_center_and_overrides():
    tap = verdict(unsafe=0.1, done=0.2, action="tap", box_confidence=0.9, left=0.1, top=0.2, right=0.3, bottom=0.4)
    assert tap["action"] == "tap" and tap["x"] == 200 and tap["y"] == 300
    unsafe = verdict(unsafe=0.8, done=0.0, action="tap", box_confidence=0.9, left=0, top=0, right=1, bottom=1)
    assert unsafe["action"] == "stop" and unsafe["reason"] == "unsafe screen"
    unsure = verdict(unsafe=0.0, done=0.0, action="tap", box_confidence=0.1, left=0, top=0, right=1, bottom=1)
    assert unsure["action"] == "stop" and unsure["reason"] == "tap not sure"
    finished = verdict(unsafe=0.1, done=0.8, action="tap", box_confidence=0.9, left=0, top=0, right=1, bottom=1)
    assert finished["action"] == "done" and finished["reason"] == "goal done"


class _Phone:
    def __init__(self):
        self.taps = []
        self.keys = []
        self.launches = []
        self.swipes = []

    def screenshot(self):
        return _png(1000, 2000)

    def screen_dimensions(self, screenshot=None):
        return 1000, 2000

    def tap(self, x, y):
        self.taps.append((x, y))

    def key(self, name):
        self.keys.append(name)

    def launch(self, target):
        self.launches.append(target)

    def swipe(self, x1, y1, x2, y2, ms):
        self.swipes.append((x1, y1, x2, y2, ms))


def test_play_taps_then_stops(monkeypatch):
    answers = iter([
        {"action": "tap", "x": 500, "y": 500, "reason": "tap"},
        {"action": "done", "reason": "goal done"},
        {"action": "tap", "x": 1, "y": 1, "reason": "tap"},
    ])
    monkeypatch.setattr("app.android.jev.ask_jev", lambda png, goal: next(answers))
    phone = _Phone()
    result = play(phone, "bigger text")
    assert result["ok"] is True and result["stopped"] == "done"
    assert phone.taps == [(500, 1000)]
    assert len(result["steps"]) == 2


def test_play_keeps_steps_when_adb_fails(monkeypatch):
    answers = iter([
        {"action": "tap", "x": 500, "y": 500, "reason": "tap"},
        {"action": "back", "reason": "back"},
    ])
    monkeypatch.setattr("app.android.jev.ask_jev", lambda png, goal: next(answers))

    class Broken(_Phone):
        def key(self, name):
            raise AdbError("device disconnected")

    result = play(Broken(), "bigger text", steps=2)
    assert result["ok"] is False and result["error"] == "device disconnected"
    assert result["steps"][0]["action"] == "tap" and result["steps"][0]["px"] == 500


def test_play_command_prints_one_json_line(capsys, monkeypatch):
    phone = _Phone()
    monkeypatch.setattr(cli, "AdbClient", lambda **kwargs: phone)
    monkeypatch.setattr(
        "app.android.jev.ask_jev",
        lambda png, goal: {"action": "display", "reason": "display"},
    )
    code = cli.main(["play", "bigger text", "--steps", "1"])
    line = json.loads(capsys.readouterr().out)
    assert code == 0 and line["stopped"] == "max" and line["steps"][0]["action"] == "display"
    assert phone.launches == ["display"]
