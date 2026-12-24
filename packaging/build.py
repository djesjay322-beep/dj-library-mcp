"""Pack everything into one Windows program: python packaging/build.py <folder>"""

import sys
from importlib import metadata
from pathlib import Path

import PyInstaller.__main__

here, out = Path(__file__).resolve().parent, Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
package = here.parent / "src" / "dj_library_mcp"
pages = [a for name in ("page.html", "desk.html") for a in ("--add-data", f"{package / name}:dj_library_mcp")]
PyInstaller.__main__.run([
    str(here / "app.py"), "--noconfirm", "--clean", "--onefile", "--name", "DJ-Pendrive", "--hide-console",
    "hide-early", "--distpath", str(out), "--workpath", str(out / "work"), "--specpath", str(out / "work"),
    "--paths", str(package.parent), *pages, "--collect-all", "pyrekordbox", "--collect-all", "sqlcipher3",
    "--collect-all", "soundfile", "--collect-submodules", "uvicorn", "--collect-submodules", "mcp.server",
    "--copy-metadata", "mcp", "--exclude-module", "mcp.cli"])

# The licences of everything that may be packed inside.
texts = ["DJ Pendrive contains the software below. Because of mutagen (GPL 2 or later), the packed program as a whole "
         "is under the GPL. Its source: https://github.com/djesjay322-beep/dj-library-mcp (MIT)."]
for d in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
    kind = d.metadata.get("License-Expression") or (d.metadata.get("License") or "").split("\n")[0]
    files = [f for f in d.files or [] if f.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))]
    texts.append("\n\n".join([f"=== {d.metadata['Name']} {d.version} {kind}"] + [
        f.locate().read_text("utf-8", "replace") for f in files if f.locate().is_file()]))
(out / "LICENSES.txt").write_text("\n\n".join(texts), "utf-8")
