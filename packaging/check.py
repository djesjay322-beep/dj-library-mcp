"""Start the packed program the way an AI app does and see if it answers: python packaging/check.py <exe>"""

import json
import subprocess
import sys

hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "check", "version": "1"}}
p = subprocess.Popen([sys.argv[1], "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")


def send(**message):
    p.stdin.write(json.dumps({"jsonrpc": "2.0"} | message) + "\n")
    p.stdin.flush()


try:
    send(id=1, method="initialize", params=hello)
    p.stdout.readline()
    send(method="notifications/initialized")
    send(id=2, method="tools/call", params={"name": "list_libraries", "arguments": {}})
    first = json.loads(p.stdout.readline())
    send(id=3, method="tools/list")
    tools = {t["name"] for t in json.loads(p.stdout.readline())["result"]["tools"]}
    assert first["id"] == 2 and not first["result"].get("isError"), first
    assert "make_gig_usb" in tools, tools
    print(f"ok, {len(tools)} tools")
finally:
    p.stdin.close()
    p.wait(20)
