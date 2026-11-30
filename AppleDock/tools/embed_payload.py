#!/usr/bin/env python3
"""Embeds appledock/*.py into install_appledock.sh as a base64 tar.gz payload."""

from __future__ import annotations

import base64
import io
import pathlib
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "install_appledock.sh"
SOURCE = ROOT / "appledock"


def main() -> int:
    if not INSTALLER.is_file() or not SOURCE.is_dir():
        raise SystemExit("Run from the AppleDock repository root")

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", compresslevel=9) as archive:
        for path in sorted(SOURCE.glob("*.py")):
            info = archive.gettarinfo(str(path), arcname=f"appledock/{path.name}")
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            with path.open("rb") as handle:
                archive.addfile(info, handle)

        session_dir = ROOT / "session"
        if session_dir.is_dir():
            for path in sorted(session_dir.iterdir()):
                if not path.is_file():
                    continue
                info = archive.gettarinfo(str(path), arcname=f"session/{path.name}")
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with path.open("rb") as handle:
                    archive.addfile(info, handle)

    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    wrapped = "\n".join(encoded[i : i + 76] for i in range(0, len(encoded), 76))

    text = INSTALLER.read_text(encoding="utf-8")
    marker = "\n: <<'APPLEDOCK_PAYLOAD'\n"
    start = text.rfind(marker)
    if start < 0:
        raise SystemExit("Payload marker not found in installer")
    content_start = start + len(marker)
    end = text.index("\nAPPLEDOCK_PAYLOAD", content_start)
    updated = text[:content_start] + wrapped + "\n" + text[end + 1 :]
    INSTALLER.write_text(updated, encoding="utf-8")
    INSTALLER.chmod(0o755)
    print(f"Embedded {len(encoded)} base64 bytes into {INSTALLER.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
