"""Optional Beatport search through the official v4 API, with the user's own API access."""

from __future__ import annotations

import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "https://api.beatport.com/v4"
_token: tuple[str, float] = ("", 0.0)


def configured() -> bool:
    token, client, secret = (os.environ.get(f"BEATPORT_{n}") for n in ("ACCESS_TOKEN", "CLIENT_ID", "CLIENT_SECRET"))
    return bool(token or (client and secret))


def _send(request: Request) -> dict:
    request.add_header("User-Agent", "dj-library-mcp")
    request.add_header("Accept", "application/json")
    try:
        with urlopen(request, timeout=20) as r:
            return json.load(r)
    except HTTPError as e:
        hint = {401: "Beatport refused the credentials.", 403: "This Beatport account has no access to that.",
                429: "Beatport asked us to slow down; try again in a minute."}
        raise RuntimeError(hint.get(e.code, f"Beatport answered with error {e.code}.")) from None


def _access_token() -> str:
    global _token
    if os.environ.get("BEATPORT_ACCESS_TOKEN"):
        return os.environ["BEATPORT_ACCESS_TOKEN"]
    if _token[1] < time.time():
        body = urlencode({"grant_type": "client_credentials", "client_id": os.environ["BEATPORT_CLIENT_ID"],
                          "client_secret": os.environ["BEATPORT_CLIENT_SECRET"]}).encode()
        reply = _send(Request(f"{API}/auth/o/token/", data=body))
        _token = (reply["access_token"], time.time() + int(reply.get("expires_in", 600)) - 60)
    return _token[0]


def search(query: str, limit: int) -> list[dict[str, object]]:
    url = f"{API}/catalog/search/?{urlencode({'q': query, 'type': 'tracks', 'per_page': limit})}"
    reply = _send(Request(url, headers={"Authorization": f"Bearer {_access_token()}"}))
    return [_row(t) for t in reply.get("tracks", [])[:limit]]


def _row(t: dict) -> dict[str, object]:
    key = t.get("key") or {}
    camelot = f"{key.get('camelot_number') or ''}{key.get('camelot_letter') or ''}"
    return {
        "title": t.get("name", ""), "mix": t.get("mix_name", ""),
        "artist": ", ".join(a.get("name", "") for a in t.get("artists") or []), "bpm": t.get("bpm"),
        "key": camelot or key.get("name", ""), "genre": (t.get("genre") or {}).get("name", ""),
        "released": t.get("publish_date", ""), "url": f"https://www.beatport.com/track/{t.get('slug')}/{t.get('id')}",
    }
