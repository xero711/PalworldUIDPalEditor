"""Tk-compatible Pal icon lookup and caching.

The game-data catalog stores explicit WebP icon paths for every known
``CharacterID``.  The GUI bundle contains matching, pre-converted PNG files
under ``resources/pal_icons`` so Tk can display them without a runtime image
library.  Catalog metadata is authoritative: filename guessing is only a
fallback for incomplete third-party catalogs.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

import tkinter as tk


LIST_ICON_PIXELS = 64
DETAIL_ICON_PIXELS = 128
ICON_SIZES = {
    "list": LIST_ICON_PIXELS,
    "detail": DETAIL_ICON_PIXELS,
}
UNKNOWN_ICON_NAME = "unknown_pal.png"
_SAFE_CHARACTER_ID = re.compile(r"^[A-Za-z0-9_+.-]+$")


def _default_icon_dir() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        return Path(bundle_root) / "resources" / "pal_icons"
    return Path(__file__).resolve().parents[2] / "resources" / "pal_icons"


def _png_name(icon_reference: Any) -> str | None:
    if not isinstance(icon_reference, str) or not icon_reference.strip():
        return None
    # Catalog paths use POSIX separators even on Windows.  Converting all
    # separators before taking the basename also prevents path traversal.
    name = PurePosixPath(icon_reference.strip().replace("\\", "/")).name
    if not name or name in {".", ".."}:
        return None
    return str(Path(name).with_suffix(".png"))


def _fallback_character_ids(character_id: str) -> tuple[str, ...]:
    """Return conservative legacy filename candidates for one ID."""

    if not _SAFE_CHARACTER_ID.fullmatch(character_id):
        return ()
    candidates = [character_id]
    for prefix in ("BOSS_", "RAID_", "SUMMON_"):
        if character_id.casefold().startswith(prefix.casefold()):
            stripped = character_id[len(prefix) :]
            if stripped and stripped not in candidates:
                candidates.append(stripped)
            break
    return tuple(candidates)


class PalIconProvider:
    """Resolve catalog icons and retain the Tk objects needed by Treeview.

    ``tk.PhotoImage`` objects disappear from widgets when Python releases the
    last reference.  This provider therefore owns a strong, path-and-size
    keyed cache for the lifetime of the GUI.
    """

    def __init__(
        self,
        master: tk.Misc,
        catalog: Any = None,
        icon_dir: str | Path | None = None,
    ) -> None:
        self.master = master
        self.catalog = catalog
        self.icon_dir = Path(icon_dir) if icon_dir is not None else _default_icon_dir()
        self.icon_dir = self.icon_dir.expanduser().resolve()
        self._photo_cache: dict[tuple[Path, str], tk.PhotoImage] = {}

    @property
    def unknown_path(self) -> Path:
        return self.icon_dir / UNKNOWN_ICON_NAME

    def set_catalog(self, catalog: Any) -> None:
        """Replace the catalog used by subsequent lookups.

        Cached image objects are path-keyed and may remain referenced by live
        Treeview rows, so changing the catalog deliberately does not destroy
        them.
        """

        self.catalog = catalog

    def resolve_path(self, character_id: Any) -> Path:
        """Resolve a ``CharacterID`` to a bundled PNG or the unknown icon."""

        if self.catalog is None:
            return self.unknown_path

        value = str(character_id or "").strip()
        metadata: Mapping[str, Any] | None = None
        if value:
            try:
                candidate = self.catalog.character_data(value)
            except (AttributeError, KeyError, TypeError, ValueError):
                candidate = None
            if isinstance(candidate, Mapping):
                metadata = candidate

        # The catalog already maps boss, raid, summon, gym and NPC aliases to
        # the correct shared art.  Always trust this explicit mapping first.
        if metadata is not None:
            explicit_name = _png_name(metadata.get("icon"))
            if explicit_name:
                explicit_path = self.icon_dir / explicit_name
                if explicit_path.is_file():
                    return explicit_path

        # Compatibility fallback for a custom/incomplete catalog.  Do not use
        # this when no catalog is configured: an unset session must be visibly
        # represented by the unknown icon.
        for fallback_id in _fallback_character_ids(value):
            fallback_path = self.icon_dir / f"T_{fallback_id}_icon_normal.png"
            if fallback_path.is_file():
                return fallback_path

        return self.unknown_path

    def get(
        self,
        character_id: Any,
        size: str = "list",
    ) -> tk.PhotoImage | None:
        """Return a cached 64px list or 128px detail image.

        Corrupt/missing character images fall back to ``unknown_pal.png``.
        ``None`` is returned only when the fallback itself cannot be loaded.
        """

        if size not in ICON_SIZES:
            expected = " / ".join(ICON_SIZES)
            raise ValueError(f"不明なアイコンサイズです: {size!r}（{expected}）")

        path = self.resolve_path(character_id)
        photo = self._get_path(path, size)
        if photo is not None or path == self.unknown_path:
            return photo
        return self._get_path(self.unknown_path, size)

    def _get_path(self, path: Path, size: str) -> tk.PhotoImage | None:
        key = (path, size)
        cached = self._photo_cache.get(key)
        if cached is not None:
            return cached
        if not path.is_file():
            return None

        try:
            source = tk.PhotoImage(master=self.master, file=str(path))
            photo = self._resize(source, ICON_SIZES[size])
        except (OSError, tk.TclError):
            return None
        self._photo_cache[key] = photo
        return photo

    @staticmethod
    def _resize(source: tk.PhotoImage, target: int) -> tk.PhotoImage:
        width = source.width()
        height = source.height()
        if width == target and height == target:
            return source
        if width >= target and height >= target:
            x_factor = width // target
            y_factor = height // target
            if x_factor > 0 and y_factor > 0 and (
                width % target == 0 and height % target == 0
            ):
                return source.subsample(x_factor, y_factor)
        if width > 0 and height > 0 and target % width == 0 and target % height == 0:
            return source.zoom(target // width, target // height)
        # Bundled assets are normalized to 128x128.  Returning an unusual
        # custom image unchanged is safer than a costly, lossy approximation.
        return source

    def clear(self) -> None:
        """Release cached Python references after all using widgets are gone."""

        self._photo_cache.clear()


__all__ = [
    "DETAIL_ICON_PIXELS",
    "ICON_SIZES",
    "LIST_ICON_PIXELS",
    "PalIconProvider",
    "UNKNOWN_ICON_NAME",
]
