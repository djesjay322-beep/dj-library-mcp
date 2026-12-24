"""Open DJ databases from a temporary copy, so the original is never locked or changed."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def snapshot(db: Path, encrypted_blob: bytes | None = None) -> Iterator:
    with tempfile.TemporaryDirectory(prefix="dj-library-mcp-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "copy.db"
        shutil.copyfile(db, copy)
        wal = db.with_name(db.name + "-wal")  # changes the app has not merged yet
        if wal.exists():
            shutil.copyfile(wal, copy.with_name(copy.name + "-wal"))
        if encrypted_blob is None:
            con = sqlite3.connect(copy)
        else:
            from pyrekordbox.utils import deobfuscate
            from sqlcipher3 import dbapi2 as sqlcipher

            con = sqlcipher.connect(str(copy))
            con.execute(f"PRAGMA key='{deobfuscate(encrypted_blob)}'")
        try:
            yield con
        finally:
            con.close()


def tree_path(node: str, names: dict[str, str], parents: dict[str, str]) -> str:
    parts, seen = [], set()
    while node in names and node not in seen:
        seen.add(node)
        parts.append(names[node].strip())
        node = parents.get(node, "")
    return " / ".join(reversed(parts))
