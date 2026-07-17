from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import pytest

from tests.dynamic_importer import import_from


catalog_module = import_from("uid_pal_editor.catalog")
pal_icons = import_from("uid_pal_editor.pal_icons")

ROOT = Path(__file__).resolve().parents[3]
GAME_DATA = ROOT / "resources" / "game_data"
PAL_ICONS = ROOT / "resources" / "pal_icons"


class FakeCatalog:
    def __init__(self, entries: dict[str, dict[str, Any]]) -> None:
        self.entries = {key.casefold(): value for key, value in entries.items()}

    def character_data(self, character_id: str) -> dict[str, Any] | None:
        return self.entries.get(character_id.casefold())


def test_explicit_catalog_icon_wins_over_character_id_guess(tmp_path: Path) -> None:
    explicit = tmp_path / "T_Anubis_icon_normal.png"
    guessed = tmp_path / "T_BOSS_Anubis_icon_normal.png"
    unknown = tmp_path / "unknown_pal.png"
    explicit.touch()
    guessed.touch()
    unknown.touch()
    catalog = FakeCatalog(
        {"BOSS_Anubis": {"icon": "/icons/pals/T_Anubis_icon_normal.webp"}}
    )

    provider = pal_icons.PalIconProvider(object(), catalog, tmp_path)

    assert provider.resolve_path("boss_anubis") == explicit


def test_unset_or_missing_catalog_uses_unknown_icon(tmp_path: Path) -> None:
    unknown = tmp_path / "unknown_pal.png"
    guessed = tmp_path / "T_Anubis_icon_normal.png"
    unknown.touch()
    guessed.touch()
    provider = pal_icons.PalIconProvider(object(), icon_dir=tmp_path)

    assert provider.resolve_path("Anubis") == unknown

    provider.set_catalog(FakeCatalog({}))
    assert provider.resolve_path("DefinitelyMissing") == unknown


def test_set_catalog_enables_subsequent_explicit_lookup(tmp_path: Path) -> None:
    expected = tmp_path / "T_Anubis_icon_normal.png"
    (tmp_path / "unknown_pal.png").touch()
    expected.touch()
    provider = pal_icons.PalIconProvider(object(), icon_dir=tmp_path)

    assert provider.resolve_path("Anubis") == tmp_path / "unknown_pal.png"

    provider.set_catalog(
        FakeCatalog({"Anubis": {"icon": "\\icons\\pals\\T_Anubis_icon_normal.webp"}})
    )
    assert provider.resolve_path("Anubis") == expected


def test_photo_images_are_resized_and_cached_by_path_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    icon = tmp_path / "T_Anubis_icon_normal.png"
    icon.touch()
    (tmp_path / "unknown_pal.png").touch()
    catalog = FakeCatalog(
        {"Anubis": {"icon": "/icons/pals/T_Anubis_icon_normal.webp"}}
    )
    loads: list[str] = []

    class FakePhoto:
        def __init__(
            self,
            *,
            master: object | None = None,
            file: str | None = None,
            width: int = 128,
            height: int = 128,
        ) -> None:
            self._width = width
            self._height = height
            if file is not None:
                loads.append(file)

        def width(self) -> int:
            return self._width

        def height(self) -> int:
            return self._height

        def subsample(self, x: int, y: int) -> "FakePhoto":
            return FakePhoto(width=self._width // x, height=self._height // y)

        def zoom(self, x: int, y: int) -> "FakePhoto":
            return FakePhoto(width=self._width * x, height=self._height * y)

    monkeypatch.setattr(pal_icons.tk, "PhotoImage", FakePhoto)
    provider = pal_icons.PalIconProvider(object(), catalog, tmp_path)

    list_icon = provider.get("Anubis", "list")
    assert list_icon is not None
    assert (list_icon.width(), list_icon.height()) == (64, 64)
    assert provider.get("Anubis", "list") is list_icon

    detail_icon = provider.get("Anubis", "detail")
    assert detail_icon is not None
    assert (detail_icon.width(), detail_icon.height()) == (128, 128)
    assert loads == [str(icon), str(icon)]


def test_corrupt_character_icon_falls_back_to_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corrupt = tmp_path / "T_Broken_icon_normal.png"
    unknown = tmp_path / "unknown_pal.png"
    corrupt.touch()
    unknown.touch()
    catalog = FakeCatalog(
        {"Broken": {"icon": "/icons/pals/T_Broken_icon_normal.webp"}}
    )

    class SelectivePhoto:
        def __init__(self, *, master: object, file: str) -> None:
            if Path(file) == corrupt:
                raise pal_icons.tk.TclError("broken PNG")

        def width(self) -> int:
            return 128

        def height(self) -> int:
            return 128

    monkeypatch.setattr(pal_icons.tk, "PhotoImage", SelectivePhoto)
    provider = pal_icons.PalIconProvider(object(), catalog, tmp_path)

    result = provider.get("Broken", "detail")

    assert result is not None


def test_unknown_size_is_rejected(tmp_path: Path) -> None:
    provider = pal_icons.PalIconProvider(object(), icon_dir=tmp_path)

    with pytest.raises(ValueError, match="不明なアイコンサイズ"):
        provider.get("Anubis", "thumbnail")


def test_bundled_catalog_aliases_resolve_to_existing_latest_icons() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)
    provider = pal_icons.PalIconProvider(object(), catalog, PAL_ICONS)

    assert provider.resolve_path("Anubis").is_file()
    assert provider.resolve_path("BOSS_Anubis") == provider.resolve_path("Anubis")
    for character_id in (
        "GYM_ElecPanda_Otomo",
        "BOSS_YakushimaBoss001",
        "WorldTreeDragon",
        "WhiteMoth_Neutral",
    ):
        resolved = provider.resolve_path(character_id)
        assert resolved.is_file(), (character_id, resolved)
        assert resolved.parent == PAL_ICONS.resolve()


def test_bundled_png_set_matches_all_converted_webp_files() -> None:
    source_stems = {
        path.stem for path in (GAME_DATA / "icons" / "pals").glob("*.webp")
    }
    converted = {
        path.stem
        for path in PAL_ICONS.glob("*.png")
        if path.name != "unknown_pal.png"
    }

    assert len(source_stems) == 456
    assert converted == source_stems
    assert (PAL_ICONS / "unknown_pal.png").is_file()

    for path in PAL_ICONS.glob("*.png"):
        header = path.read_bytes()[:24]
        assert header[:8] == b"\x89PNG\r\n\x1a\n", path
        assert header[12:16] == b"IHDR", path
        assert struct.unpack(">II", header[16:24]) == (128, 128), path
