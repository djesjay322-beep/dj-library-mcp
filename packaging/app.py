"""Start of the packed program: a double click opens the window, an AI app starts it with --mcp."""

import sys

from dj_library_mcp.server import main

if len(sys.argv) == 1:
    sys.argv.append("--desk")
main()
