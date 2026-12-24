"""A small window for people who do not use a terminal: it runs in the browser, on this computer only.

It shows the connected sticks, connects the AI app, tries a stick with a test playlist, and goes back to a backup.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from . import __version__, server, usbwrite

NAME = "DJ Pendrive"
IDLE = 15 * 60  # seconds without the page before the program stops


# --- connecting an AI app -----------------------------------------------------------------------


def _home_of_program() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / NAME
    return Path.home() / ".local" / "share" / "dj-pendrive"


def command() -> list[str]:
    """How an AI app starts the server. The packed program is first copied to a place where it can stay."""
    if not getattr(sys, "frozen", False):
        return [sys.executable, "-m", "dj_library_mcp"]
    here, there = Path(sys.executable), _home_of_program() / Path(sys.executable).name
    if here.resolve() != there.resolve():
        there.parent.mkdir(parents=True, exist_ok=True)
        fresh = there.with_name(there.name + ".new")
        shutil.copyfile(here, fresh)
        try:
            os.replace(fresh, there)
        except PermissionError:  # an AI app is running the copy that is there
            fresh.unlink(missing_ok=True)
            if not there.exists():
                raise
    return [str(there), "--mcp"]


def claude_desktop_config() -> Path | None:
    """The settings file of the Claude desktop app, when the app is installed."""
    if sys.platform == "win32":
        packages = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Packages"
        places = [p / "LocalCache" / "Roaming" / "Claude" for p in packages.glob("Claude_*")]
        places.append(Path(os.environ.get("APPDATA", Path.home())) / "Claude")
    elif sys.platform == "darwin":
        places = [Path.home() / "Library" / "Application Support" / "Claude"]
    else:
        places = [Path.home() / ".config" / "Claude"]
    return next((p / "claude_desktop_config.json" for p in places if p.is_dir()), None)


def connect_claude_desktop() -> str:
    """Add this program to the app's settings. Everything else in the file stays, and the old file is kept."""
    config = claude_desktop_config()
    if config is None:
        raise ToolError("The Claude app is not installed on this computer. Get it at claude.ai/download, open it once, "
                        "then press this again.")
    settings: dict[str, Any] = {}
    if config.exists():
        text = config.read_text("utf-8-sig")
        try:
            settings = json.loads(text) if text.strip() else {}
        except ValueError:
            settings = None  # type: ignore[assignment]
        if not isinstance(settings, dict) or not isinstance(settings.get("mcpServers", {}), dict):
            raise ToolError(f"The settings file of the Claude app is damaged, so it was not changed: {config}")
        shutil.copyfile(config, config.with_name(f"{config.name}.{datetime.now():%Y%m%d-%H%M%S}.bak"))
    program, *arguments = command()
    settings.setdefault("mcpServers", {})["dj-library"] = {"command": program, "args": arguments}
    fresh = config.with_name(config.name + ".new")
    fresh.write_text(json.dumps(settings, indent=2, ensure_ascii=False), "utf-8")
    os.replace(fresh, config)
    return "Connected. Close the Claude app completely, open it again, and ask it for a playlist."


def connect_claude_code() -> str:
    claude = shutil.which("claude")
    if not claude:
        raise ToolError("Claude Code is not installed on this computer.")
    listed = subprocess.run([claude, "mcp", "get", "dj-library"], capture_output=True, text=True, timeout=60,
                            check=False)
    if listed.returncode == 0:
        return "Claude Code is already connected."
    run = subprocess.run([claude, "mcp", "add", "--scope", "user", "dj-library", "--", *command()],
                         capture_output=True, text=True, timeout=60, check=False)
    if run.returncode:
        raise ToolError(f"Claude Code said: {(run.stderr or run.stdout).strip()[:300]}")
    return "Connected. Start Claude Code again and ask it for a playlist."


# --- the page -----------------------------------------------------------------------------------


def state() -> dict[str, Any]:
    libraries = server.store.libraries()
    sticks = []
    for lib in libraries:
        if lib.app == "rekordbox USB":
            root = Path(lib.location)
            sticks.append({"id": lib.source, "place": str(root), "songs": len(lib.tracks),
                           "playlists": len(lib.playlists), "backups": usbwrite.list_backups(root)[:20],
                           "testing": any(p.path == server.TEST_NAME for p in lib.playlists),
                           "tested": server._tested().get(str(os.stat(root).st_dev), {}).get("player", None)})
    known = {s["place"].rstrip("\\/").casefold() for s in sticks}
    empty = [n for n, p in server.drives() if str(p).rstrip("\\/").casefold() not in known and not any(
        lib.location.casefold().startswith(str(p).rstrip("\\/").casefold()) for lib in libraries)]
    from pyrekordbox.utils import get_rekordbox_pid

    return {"version": __version__, "sticks": sticks, "empty": empty, "rekordbox_open": bool(get_rekordbox_pid()),
            "computer": [{"app": lib.app, "songs": len(lib.tracks)} for lib in libraries if lib.app != "rekordbox USB"],
            "claude_app": claude_desktop_config() is not None, "claude_code": bool(shutil.which("claude"))}


def build(key: str, seen: list[float]) -> Starlette:
    """Only someone who has the key in the address can use this, so other web pages cannot."""
    page = files("dj_library_mcp").joinpath("desk.html").read_text("utf-8")
    use = {name: server.TOOLS[name][0] for name in ("test_usb_stick", "restore_usb_backup")}
    actions = {
        "connect-app": lambda a: connect_claude_desktop(), "connect-code": lambda a: connect_claude_code(),
        "test": lambda a: use["test_usb_stick"](a["stick"]),
        "test-result": lambda a: use["test_usb_stick"](a["stick"], a["result"], str(a.get("player", ""))[:60]),
        "restore": lambda a: use["restore_usb_backup"](a["stick"], str(a["backup"]) or "missing"),
    }

    def allowed(request: Request) -> bool:
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        return secrets.compare_digest(request.path_params["key"], key) and host in ("127.0.0.1", "localhost")

    def show(request: Request) -> Response:
        if not allowed(request):
            return Response(status_code=404)
        seen[0] = time.monotonic()
        return HTMLResponse(page, headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                       "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                                       "frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    def look(request: Request) -> Response:
        if not allowed(request):
            return Response(status_code=404)
        seen[0] = time.monotonic()
        return JSONResponse(state())

    async def act(request: Request) -> Response:
        action = actions.get(request.path_params["action"])
        if not allowed(request) or action is None:
            return Response(status_code=404)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return Response(status_code=415)
        seen[0] = time.monotonic()
        from starlette.concurrency import run_in_threadpool

        try:
            return JSONResponse({"done": await run_in_threadpool(action, await request.json())})
        except (ToolError, OSError, KeyError, ValueError, subprocess.SubprocessError) as e:
            return JSONResponse({"problem": str(e)}, status_code=400)

    return Starlette(routes=[Route("/{key}/", show), Route("/{key}/state", look),
                             Route("/{key}/do/{action}", act, methods=["POST"])])


def run(show: bool = True, port: int = 0) -> None:
    import socket

    import uvicorn

    key, seen = secrets.token_urlsafe(24), [time.monotonic()]
    sock = socket.socket()
    sock.bind(("127.0.0.1", port))
    address = f"http://127.0.0.1:{sock.getsockname()[1]}/{key}/"
    web = uvicorn.Server(uvicorn.Config(build(key, seen), log_level="warning"))

    def watch() -> None:
        while not web.should_exit:
            time.sleep(5)
            if time.monotonic() - seen[0] > IDLE:
                web.should_exit = True

    threading.Thread(target=watch, daemon=True).start()
    print(f"{NAME}: {address}", flush=True)
    if show:
        threading.Timer(0.8, webbrowser.open, [address]).start()
    web.run(sockets=[sock])
