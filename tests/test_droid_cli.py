from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.android import cli
from app.android.adb import AdbClient, AdbError, ConnectedDevice


class FakeClient:
    def __init__(self, **kwargs):
        self.options = kwargs
        self.calls = []

    def selected_device(self):
        return ConnectedDevice("test-123", "device", "Pixel")

    def screen_dimensions(self, screenshot=None):
        return 200, 400

    def screenshot(self):
        return b"\x89PNG-test"

    def tap(self, x, y):
        self.calls.append((x, y))


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient()
    def factory(**kwargs):
        client.options = kwargs
        return client
    monkeypatch.setattr(cli, "AdbClient", factory)
    monkeypatch.setattr(cli, "screen_unsafe", lambda png: False)
    return client


def run(capsys, *args):
    code = cli.main(list(args))
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    return code, json.loads(lines[0])


def test_status_and_tap_json(capsys, fake, monkeypatch):
    monkeypatch.setenv("ANDROID_SERIAL", "test-123")
    monkeypatch.setenv("ADB_PATH", "custom-adb")
    assert run(capsys, "status") == (0, {"ok": True, "serial": "test-123", "model": "Pixel", "width": 200, "height": 400})
    assert fake.options == {"adb_path": "custom-adb", "serial": "test-123"}
    assert run(capsys, "tap", "15", "30") == (0, {"ok": True, "action": "tap", "x": 15, "y": 30})
    assert fake.calls == [(15, 30)]


def test_shot_writes_absolute_path(capsys, fake):
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
        path = Path(directory) / "shot.png"
        assert run(capsys, "shot", "-o", str(path)) == (0, {"ok": True, "path": str(path), "width": 200, "height": 400})
        assert path.read_bytes() == fake.screenshot()


def test_normalized_tap_and_swipe(capsys, fake):
    assert run(capsys, "tap", "250", "750", "--norm") == (0, {"ok": True, "action": "tap", "x": 50, "y": 300})
    assert fake.calls == [(50, 300)]
    fake.swipe = lambda *coords: fake.calls.append(coords)
    assert run(capsys, "swipe", "0", "500", "1000", "250", "--norm", "--ms", "450") == (0, {"ok": True, "action": "swipe", "x1": 0, "y1": 200, "x2": 200, "y2": 100, "ms": 450})
    assert fake.calls[-1] == (0, 200, 200, 100, 450)


def test_tap_swipe_and_type_stop_on_unsafe_screen(capsys, fake, monkeypatch):
    monkeypatch.setattr(cli, "screen_unsafe", lambda png: True)
    assert run(capsys, "tap", "1", "2") == (1, {"ok": False, "error": "unsafe screen"})
    assert fake.calls == []
    assert run(capsys, "swipe", "1", "2", "3", "4") == (1, {"ok": False, "error": "unsafe screen"})
    assert run(capsys, "type", "hi") == (1, {"ok": False, "error": "unsafe screen"})


def test_adb_error_and_bad_arguments_return_json(capsys, fake):
    def fail(*args):
        raise AdbError("device disconnected")
    fake.tap = fail
    assert run(capsys, "tap", "1", "2") == (1, {"ok": False, "error": "device disconnected"})
    code, result = run(capsys, "tap", "nope", "2")
    assert code == 1 and result["ok"] is False and "invalid int value" in result["error"]


class RecordingClient(AdbClient):
    def __init__(self, output=""):
        super().__init__()
        self.output = output
        self.calls = []

    def _run(self, args, **kwargs):
        self.calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, stdout=self.output, stderr="")


def test_text_escaping_and_non_ascii():
    client = RecordingClient()
    client.type_text("hi there;$(id)")
    assert client.calls == [(["shell", "input", "text", "'hi%sthere;$(id)'"], {})]
    with pytest.raises(AdbError, match="Korean, emoji"):
        client.type_text("안녕")
    assert len(client.calls) == 1


def test_launch_and_key_validation():
    client = RecordingClient()
    client.launch("wifi")
    assert client.calls[-1][0] == ["shell", "am", "start", "-a", "android.settings.WIFI_SETTINGS"]
    client.launch("com.example_app")
    assert client.calls[-1][0] == ["shell", "monkey", "-p", "com.example_app", "-c", "android.intent.category.LAUNCHER", "1"]
    with pytest.raises(AdbError, match="Invalid Android package"):
        client.launch("bad;name")
    with pytest.raises(AdbError, match="Valid names: back, home, enter, recents"):
        client.key("unknown")
    assert len(client.calls) == 2


def test_ui_elements_parse_centers_and_malformed_xml():
    client = RecordingClient('''<?xml version="1.0"?><hierarchy><node text="Wi-Fi" content-desc="" resource-id="android:id/title" clickable="true" bounds="[10,20][110,60]"/><node text="" content-desc="Open" bounds="[30,100][70,180]"/><node text="" bounds="[0,0][5,5]"/></hierarchy>\nUI hierarchy dumped to: /dev/tty\n''')
    assert client.ui_elements() == [
        {"text": "Wi-Fi", "desc": "", "id": "android:id/title", "clickable": True, "center_x": 60, "center_y": 40},
        {"text": "", "desc": "Open", "id": "", "clickable": False, "center_x": 50, "center_y": 140},
    ]
    assert client.calls[-1] == (["exec-out", "uiautomator", "dump", "/dev/tty"], {"timeout_seconds": 60})
    client.output = "not XML"
    with pytest.raises(AdbError, match="uiautomator XML"):
        client.ui_elements()


def test_ui_elements_parse_android_13_typo_trailer():
    client = RecordingClient('<hierarchy><node text="Open" bounds="[10,20][30,40]"/></hierarchy>\nUI hierchary dumped to: /dev/tty\n')
    assert client.ui_elements() == [
        {"text": "Open", "desc": "", "id": "", "clickable": False, "center_x": 20, "center_y": 30},
    ]
