"""The window for people without a terminal."""

import json

import pytest
from starlette.testclient import TestClient

from dj_library_mcp import desk, server, usbwrite
from dj_library_mcp.store import Store

KEY = "k" * 32


@pytest.fixture
def page(both_formats, monkeypatch):
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)
    monkeypatch.setattr(server, "drives", lambda: [])
    monkeypatch.setenv("DJ_LIBRARY_PATHS", str(both_formats))
    monkeypatch.setattr(server, "store", Store())
    return TestClient(desk.build(KEY, [0.0]), base_url="http://127.0.0.1")


def do(page, action, **body):
    return page.post(f"/{KEY}/do/{action}", json=body)


def test_only_with_the_key_and_from_this_computer(page):
    assert page.get(f"/{KEY}/").status_code == 200
    assert page.get("/wrong/").status_code == page.get("/wrong/state").status_code == 404
    assert page.get(f"/{KEY}/state", headers={"host": "evil.example"}).status_code == 404
    assert page.post(f"/{KEY}/do/restore", content="{}", headers={"content-type": "text/plain"}).status_code == 415
    assert do(page, "shell").status_code == 404


def test_test_playlist_and_restore(page, both_formats):
    folder = both_formats / "PIONEER" / "rekordbox"
    before = usbwrite._hashes(folder)
    assert do(page, "test", stick="usb-1").status_code == 200
    stick = page.get(f"/{KEY}/state").json()["sticks"][0]
    assert stick["testing"] and stick["tested"] is None and len(stick["backups"]) == 1
    assert do(page, "test-result", stick="usb-1", result="works", player="XDJ").status_code == 200
    stick = page.get(f"/{KEY}/state").json()["sticks"][0]
    assert not stick["testing"] and stick["tested"] == "XDJ"
    now = usbwrite._hashes(folder)
    assert do(page, "restore", stick="usb-1", backup=stick["backups"][-1]["backup"]).status_code == 200
    assert usbwrite._hashes(folder) == before
    usbwrite.restore(both_formats)  # going back can be undone as well
    assert usbwrite._hashes(folder) == now
    assert "no backup" in do(page, "restore", stick="usb-1", backup="").json()["problem"]


def test_backup_of_another_stick_is_not_offered(page, both_formats):
    do(page, "test", stick="usb-1")
    f = next(usbwrite.backups_dir().glob("*/backup.json"))
    f.write_text(json.dumps(json.loads(f.read_text("utf-8")) | {"disk": "another"}), "utf-8")
    assert usbwrite.list_backups(both_formats) == []
    with pytest.raises(usbwrite.CannotWrite, match="no backup"):
        usbwrite.restore(both_formats, force=True)


def test_connecting_keeps_the_other_settings(tmp_path, monkeypatch):
    config = tmp_path / "Claude" / "claude_desktop_config.json"
    monkeypatch.setattr(desk, "claude_desktop_config", lambda: config)
    config.parent.mkdir()
    desk.connect_claude_desktop()
    config.write_text('{"theme": "dark", "mcpServers": {"other": {"command": "x"}}}', "utf-8")
    desk.connect_claude_desktop()
    saved = json.loads(config.read_text("utf-8"))
    assert saved["theme"] == "dark" and set(saved["mcpServers"]) == {"other", "dj-library"}
    assert len(list(config.parent.glob("*.bak"))) == 1
    config.write_text("{broken", "utf-8")
    with pytest.raises(Exception, match="damaged"):
        desk.connect_claude_desktop()
    assert config.read_text("utf-8") == "{broken"
