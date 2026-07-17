from __future__ import annotations

import importlib
import sys
from pathlib import Path


PROJECT_ROOT = Path(
    getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])
)
PALSAV_SOURCE = PROJECT_ROOT / "src" / "palsav"


def ensure_palsav_runtime() -> None:
    """Prefer the forked source parser and locate a Windows palooz extension."""

    source = str(PALSAV_SOURCE)
    if source not in sys.path:
        sys.path.insert(0, source)

    try:
        module = importlib.import_module("palooz")
        if hasattr(module, "decompress") and hasattr(module, "compress"):
            return
        # ``src/palsav/palooz`` is also a source directory. Without a built
        # extension Python can import it as an empty namespace package.
        sys.modules.pop("palooz", None)
    except ImportError:
        pass

    candidates = (
        PROJECT_ROOT / "runtime",
        PROJECT_ROOT.parent / "InventoryOverwriteTool" / "runtime",
    )
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        candidate_text = str(candidate)
        if candidate_text not in sys.path:
            # Keep the local palsav source ahead of a legacy runtime/palsav package.
            sys.path.append(candidate_text)
        try:
            module = importlib.import_module("palooz")
            if hasattr(module, "decompress") and hasattr(module, "compress"):
                return
            sys.modules.pop("palooz", None)
        except ImportError:
            continue

    raise RuntimeError(
        "palooz Oodle拡張を利用できません。src/palsav/paloozをインストール／"
        "ビルドするか、対応するpalooz .pydをruntimeフォルダーへ配置してください。"
    )


ensure_palsav_runtime()
