from __future__ import annotations

import os
import sys
from pathlib import Path


def _configure_requested_utf8_streams() -> None:
    """Honor the UTF-8 contract used by the WPF/backend JSON protocol.

    CPython applies PYTHONIOENCODING during interpreter startup, but a frozen
    PyInstaller console executable can already have selected the active Windows
    code page before Python-level startup runs.  Reconfigure only when the
    caller explicitly requested UTF-8 so an ordinary interactive console keeps
    its native encoding.
    """

    requested = os.environ.get("PYTHONIOENCODING", "").split(":", 1)[0].lower()
    utf8_mode = os.environ.get("PYTHONUTF8", "").strip().lower()
    if requested not in {"utf-8", "utf8"} and utf8_mode not in {"1", "true", "yes", "on"}:
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="strict")


_configure_requested_utf8_streams()


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from uid_pal_editor.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
