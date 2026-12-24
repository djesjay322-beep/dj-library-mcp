"""The Android app on a virtual phone. Runs only where DJ_PHONE_APK names the app and a phone is connected."""

import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

import anyio
import pytest
from mcp import Client

from dj_library_mcp import usbwrite

APK = os.environ.get("DJ_PHONE_APK", "")
SHOTS = Path(os.environ.get("DJ_PHONE_SHOTS", "phone-shots"))
KEY, APP, PORT = "p" * 43, "io.github.djesjay322beep.djpendrive", 8765
pytestmark = pytest.mark.skipif(not APK, reason="needs an Android phone")


def adb(*args, check=True):
    p = subprocess.run(["adb", *args], capture_output=True, timeout=120, check=False)
    assert not check or p.returncode == 0, f"adb {args}: {p.stdout[-500:]} {p.stderr[-500:]}"
    return p.stdout


def screen():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", check=False)
    text = adb("exec-out", "cat", "/sdcard/ui.xml", check=False).decode("utf-8", "replace")
    try:
        return [n.attrib for n in ElementTree.fromstring(text).iter("node")]
    except ElementTree.ParseError:
        return []


def touch(node):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", node["bounds"]))
    if x2 <= x1 or y2 <= y1:
        return False
    now = adb("shell", "date", "+%T", check=False).decode().strip()
    print(now, "tap", node.get("text") or node.get("content-desc"), node["bounds"])
    adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    time.sleep(1.5)
    return True


def see(pattern, seconds=90, tap=False, kind=""):
    end, nodes = time.time() + seconds, []
    while time.time() < end:
        nodes = screen()
        if any("isn't responding" in n.get("text", "") for n in nodes):  # the slow virtual phone itself
            for n in nodes:
                if n.get("text") == "Wait":
                    touch(n)
            continue
        for n in nodes:
            if kind in n.get("resource-id", "") and any(
                    re.fullmatch(pattern, n.get(k, ""), re.I | re.S) for k in ("text", "content-desc")):
                if not tap or touch(n):
                    return n
        time.sleep(1)
    shot(f"problem-{time.time():.0f}")
    crash = adb("logcat", "-b", "crash", "-d", "-t", "60", check=False).decode("utf-8", "replace")
    log = adb("logcat", "-b", "main,system,events", "-d", check=False).decode("utf-8", "replace").splitlines()
    wanted = "DjPendrive|CONSOLE|wm_on_|am_proc_died.*(webview|djpendrive)|Render process"
    ours = [x for x in log if re.search(wanted, x)][-90:]
    print("CRASHES\n" + crash + "\nABOUT THE APP\n" + "\n".join(ours))
    raise AssertionError(f"not on the screen: {pattern}\n" + "\n".join(
        sorted({n.get(k, "") for n in nodes for k in ("text", "content-desc")})))


def shot(name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    (SHOTS / f"{name}.png").write_bytes(adb("exec-out", "screencap", "-p", check=False))


def open_drive():
    """In Android's own chooser. A slow phone can miss a tap while its menu slides in, so look, and tap again."""
    for _ in range(4):
        see("Show roots", tap=True)
        shot("drives")
        see(".*(virtual|sd card|usb).*", tap=True, kind="android:id/title")  # in the menu, not in the path on top
        for _ in range(5):
            if any(re.fullmatch("Files (in|on) .*(virtual|sd card|usb).*", n.get("text", ""), re.I) for n in screen()):
                return
            time.sleep(1)
    raise AssertionError("Android's chooser does not open the drive")


def new_folder(name):
    """As a DJ would: open the drive, make the folder, choose it."""
    open_drive()
    see("New folder", tap=True)
    adb("shell", "input", "text", name)
    see("OK", tap=True)
    see(name)
    time.sleep(2)
    if not any(n.get("text") == f"Files in {name}" for n in screen()):
        see(name, tap=True)
    shot(f"empty-choose-{name}")
    see("Use this folder", tap=True)
    see("Allow", tap=True)


@pytest.fixture
def address(tmp_path):
    env = os.environ | {"DJ_LIBRARY_KEY": KEY, "DJ_LIBRARY_DATA": str(tmp_path / "data"),
                        "DJ_LIBRARY_URL": f"http://localhost:{PORT}"}
    p = subprocess.Popen([sys.executable, "-m", "dj_library_mcp", "--web", "--port", str(PORT)], env=env)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=2)
            break
        except OSError:
            time.sleep(0.5)
    yield f"http://localhost:{PORT}/{KEY}/"
    p.terminate()
    p.wait(20)


def assistant(address, name):
    async def go():
        async with Client(address + "mcp") as c:
            async def call(tool, **args):
                r = await c.call_tool(tool, args)
                assert not r.is_error, r.content
                return r.structured_content
            source = (await call("list_libraries"))["libraries"][0]["source"]
            found = (await call("search_tracks", bpm_min=100))["tracks"][:3]
            await call("add_playlist_to_usb", source=source, refs=[t["ref"] for t in found], name=name)
            return [t["title"] for t in found]
    return anyio.run(go)


def calm():
    """The phone's own home screen sometimes freezes on a slow machine, and its message covers the app."""
    adb("shell", "settings", "put", "global", "hide_error_dialogs", "1")


def plug_in():
    """A removable drive inside the virtual phone, formatted as FAT like a pendrive."""
    adb("root")
    adb("wait-for-device")
    adb("shell", "sm", "set-virtual-disk", "true")
    for _ in range(30):
        disks = adb("shell", "sm", "list-disks").decode().split()
        if disks:
            break
        time.sleep(1)
    adb("shell", "sm", "partition", disks[0], "public")
    for _ in range(60):
        ready = re.search(r"public:\S+ mounted (\S+)", adb("shell", "sm", "list-volumes", "public").decode())
        if ready:
            return f"/mnt/media_rw/{ready.group(1)}"
        time.sleep(1)
    raise AssertionError("the virtual drive did not start")


@pytest.mark.parametrize("place", ["folder", "removable drive"])
def test_from_the_app_to_the_pendrive(both_formats, address, tmp_path, place):
    calm()
    top = plug_in() if place == "removable drive" else "/sdcard/MYSTICK"
    adb("logcat", "-c", check=False)
    adb("install", "-r", APK)
    adb("shell", "pm", "clear", APP)
    adb("reverse", f"tcp:{PORT}", f"tcp:{PORT}")
    adb("shell", "mkdir", "-p", top)
    adb("shell", "rm", "-rf", "/data/local/tmp/PIONEER")
    adb("push", str(both_formats / "PIONEER"), "/data/local/tmp/")
    adb("shell", "cp", "-r", "/data/local/tmp/PIONEER", top + "/")

    adb("shell", "am", "start", "-n", f"{APP}/.MainActivity", "-a", "android.intent.action.SEND", "-t", "text/plain",
        "--es", "android.intent.extra.TEXT", address + "mcp")
    see("Paste your private DJ link")
    shot(f"{place}-1-link")
    see("Open", tap=True)
    see("Load my songs", tap=True)
    see("Next", tap=True)
    if place == "folder":
        see("MYSTICK", tap=True)
    else:
        open_drive()
        see("PIONEER", tap=True)
    shot(f"{place}-2-choose")
    see("Use this folder", tap=True)
    see("Allow", tap=True)
    see("Your songs are loaded")
    shot(f"{place}-3-loaded")

    songs = assistant(address, "From the phone")
    adb("shell", "input", "keyevent", "HOME")
    time.sleep(2)
    adb("shell", "am", "start", "-n", f"{APP}/.MainActivity")  # and no question about the folder this time
    see("Not on your pendrive yet")
    see("Save to my pendrive", tap=True)
    shot(f"{place}-4-pressed")
    see("Ready to play")
    shot(f"{place}-5-ready")

    back = tmp_path / "back"
    back.mkdir()
    adb("shell", "sync")
    adb("pull", top + "/PIONEER", str(back))
    for lib in usbwrite._read_each(back / "PIONEER" / "rekordbox", back).values():
        mine = [p for p in lib.playlists if p.path == "From the phone"]
        assert len(mine) == 1 and [t.title for t in lib.tracks_of(mine[0])] == songs
        assert any("Garba Night" in p.path for p in lib.playlists)


def test_empty_pendrive(song, address, tmp_path):
    """Songs from the phone, a playlist from the assistant, and an empty drive: no computer anywhere."""
    calm()
    top = plug_in()
    adb("install", "-r", APK)
    adb("shell", "pm", "clear", APP)
    adb("reverse", f"tcp:{PORT}", f"tcp:{PORT}")
    adb("push", str(song(tmp_path / "phonesong.wav", bpm=120)), "/sdcard/Download/")
    for n, bpm in enumerate((100, 126), 1):  # the others arrive as if chosen earlier
        data = song(tmp_path / f"earlier {n}.wav", bpm=bpm).read_bytes()
        urllib.request.urlopen(urllib.request.Request(f"{address}songs?name=earlier{n}.wav", data), timeout=60)

    adb("shell", "am", "start", "-n", f"{APP}/.MainActivity", "-a", "android.intent.action.SEND", "-t", "text/plain",
        "--es", "android.intent.extra.TEXT", address)
    see("Open", tap=True)
    see("Choose (more )?songs", tap=True)
    see("Show roots", tap=True)
    see("Downloads", tap=True)
    shot("empty-1-songs")
    see("phonesong.*", tap=True)
    see("3 songs ready.*")
    shot("empty-2-ready")

    async def plan():
        async with Client(address + "mcp") as c:
            found = (await c.call_tool("search_tracks", {"sources": ["my-songs"]})).structured_content["tracks"]
            r = await c.call_tool("add_playlist_to_usb", {
                "source": "new", "refs": [t["ref"] for t in found], "name": "Opening night"})
            assert not r.is_error, r.content
            return [t["title"] for t in found]
    songs = anyio.run(plan)
    adb("shell", "input", "keyevent", "HOME")
    time.sleep(2)
    adb("shell", "am", "start", "-n", f"{APP}/.MainActivity")
    see("Save to my pendrive", tap=True)
    see("Next", tap=True)
    new_folder("PIONEER")
    see("OK", tap=True)  # yes, this is the empty pendrive
    see("Choose the Contents folder", tap=True)
    shot("empty-4-contents")
    see("Next", tap=True)
    new_folder("Contents")
    shot("empty-5-after")
    see("Ready to play")
    shot("empty-6-ready")

    back = tmp_path / "back"
    back.mkdir()
    adb("shell", "sync")
    adb("pull", top + "/PIONEER", str(back))
    adb("pull", top + "/Contents", str(back))
    for lib in usbwrite._read_each(back / "PIONEER" / "rekordbox", back).values():
        assert [(p.path, [t.title for t in lib.tracks_of(p)]) for p in lib.playlists] == [("Opening night", songs)]
        for t in lib.tracks.values():
            assert os.path.getsize(t.path) > 1_000_000 and os.path.isfile(t.analysis)
    first = (back / "Contents").rglob("phonesong.wav")
    assert next(first).read_bytes() == (tmp_path / "phonesong.wav").read_bytes()
