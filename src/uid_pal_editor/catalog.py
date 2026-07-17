"""Versioned, read-only indexes over bundled Palworld game data.

Palworld saves contain stable asset identifiers rather than translated labels.
The catalog therefore validates asset IDs, while the adjacent manifest binds
the bundled data to a known game/server build and detects stale or modified
resources without attempting a network update.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .properties import WORK_SUITABILITY_IDS, WORK_SUITABILITY_ORDER


CATALOG_MANIFEST = "catalog_manifest.json"
JA_JP_CATALOG = "ja-JP.json"
PALSERVER_APP_ID = "2394010"
SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD = "safe_universal_active_skills"
NON_PLAYER_ROSTER_FIELD = "non_player_roster_character_ids"
SELECTABLE_CHARACTER_COUNT_FIELD = "selectable_character_count"
PASSIVE_CLASS_NORMAL = "normal"
PASSIVE_CLASS_LIMITED = "limited"
PASSIVE_CLASS_RARE = "rare"
PASSIVE_CLASS_WORLD_TREE = "world_tree"
PASSIVE_CLASS_MUTATION = "mutation"
PASSIVE_CLASS_INTERNAL = "internal"
PASSIVE_CLASS_UNKNOWN = "unknown"
SELECTABLE_PASSIVE_CLASSES = frozenset(
    {
        PASSIVE_CLASS_NORMAL,
        PASSIVE_CLASS_LIMITED,
        PASSIVE_CLASS_RARE,
        PASSIVE_CLASS_WORLD_TREE,
        PASSIVE_CLASS_MUTATION,
    }
)
REQUIRED_CATALOG_FILES = (
    "characters.json",
    "skills.json",
    JA_JP_CATALOG,
    "pals_learnset.json",
    "pal_exp_table.json",
    "friendship.json",
)
_SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


def _default_game_data_dir() -> Path:
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        return Path(bundle_root) / "resources" / "game_data"
    return Path(__file__).resolve().parents[2] / "resources" / "game_data"


def _resolve_game_data_dir(directory: str | Path | None) -> Path:
    base = Path(directory) if directory is not None else _default_game_data_dir()
    if not (base / "characters.json").is_file() and (base / "game_data").is_dir():
        base = base / "game_data"
    return base.resolve()


def _read_object(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        error_code = exc.errno if exc.errno is not None else "不明"
        raise ValueError(
            f"ゲームデータカタログを読み込めません: {path} "
            f"（OSエラーコード: {error_code}）"
        ) from None
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"ゲームデータカタログのJSON形式が不正です: {path} "
            f"（{exc.lineno}行{exc.colno}列）"
        ) from None
    if not isinstance(value, dict):
        raise ValueError(f"ゲームデータカタログのルートはオブジェクト形式が必要です: {path}")
    return value


def _validated_pal_exp_totals(
    payload: Mapping[str, Any], max_level: int, path: Path
) -> dict[int, int]:
    """Return the build-bound Pal EXP thresholds or reject the table.

    ``PalTotalEXP`` is the cumulative EXP stored in ``Level.sav``.  A missing,
    boolean, negative, or non-increasing threshold would make a permissive
    editor cap unsafe, so a versioned catalog is deliberately fail-closed.
    Rows above the build's declared maximum level are retained in the source
    file for upstream compatibility but are not exposed by this catalog.
    """

    if isinstance(max_level, bool) or not isinstance(max_level, int) or max_level < 1:
        raise ValueError(
            f"カタログのmax_levelが無効です: {path}: {max_level!r}"
        )

    totals: dict[int, int] = {}
    previous: int | None = None
    for level in range(1, max_level + 1):
        row = payload.get(str(level))
        if not isinstance(row, Mapping):
            raise ValueError(
                f"パル経験値テーブルにレベル{level}の行がありません: {path}"
            )
        value = row.get("PalTotalEXP")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(
                f"レベル{level}のPalTotalEXPは0以上の整数で指定してください: {path}"
            )
        if previous is not None and value <= previous:
            raise ValueError(
                f"PalTotalEXPはレベル{level}で増加する必要があります: "
                f"{value} <= {previous} ({path})"
            )
        totals[level] = value
        previous = value
    return totals


def _asset_ids(items: Any) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {
        str(item["asset"])
        for item in items
        if isinstance(item, dict)
        and isinstance(item.get("asset"), str)
        and item["asset"]
    }


def _asset_names(items: Any) -> dict[str, str]:
    if not isinstance(items, list):
        return {}
    result: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        asset = item.get("asset")
        name = item.get("name")
        if isinstance(asset, str) and asset and isinstance(name, str) and name:
            result[asset] = name
    return result


def _asset_objects(items: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(items, list):
        return {}
    result: dict[str, Mapping[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        asset = item.get("asset")
        if isinstance(asset, str) and asset:
            result[asset] = dict(item)
    return result


def _localized_entries(
    payload: Mapping[str, Any], section: str
) -> dict[str, Mapping[str, Any]]:
    """Return well-formed per-asset entries from one locale overlay."""

    raw = payload.get(section)
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, Mapping[str, Any]] = {}
    for asset, value in raw.items():
        if not isinstance(asset, str) or not asset or not isinstance(value, Mapping):
            continue
        name = value.get("name")
        description = value.get("description")
        if not (
            isinstance(name, str)
            and name
            or isinstance(description, str)
            and description
        ):
            continue
        result[asset] = dict(value)
    return result


def _localized_names(
    english_names: Mapping[str, str],
    localized: Mapping[str, Mapping[str, Any]],
) -> dict[str, str]:
    """Overlay Japanese names while retaining English and asset-ID fallbacks."""

    result = dict(english_names)
    folded_assets = {asset.casefold(): asset for asset in result}
    for localized_asset, localized_data in localized.items():
        asset = folded_assets.get(localized_asset.casefold())
        name = localized_data.get("name")
        if asset is not None and isinstance(name, str) and name:
            result[asset] = name
    return result


def _localized_metadata(
    metadata: Mapping[str, Mapping[str, Any]],
    localized: Mapping[str, Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    """Merge official Japanese fields without replacing English metadata."""

    result = {asset: dict(value) for asset, value in metadata.items()}
    folded_assets = {asset.casefold(): asset for asset in result}
    for localized_asset, localized_data in localized.items():
        asset = folded_assets.get(localized_asset.casefold())
        if asset is None:
            continue
        value = dict(result[asset])
        name = localized_data.get("name")
        if isinstance(name, str) and name:
            value["name_ja_JP"] = name
            raw_names = value.get("localized_names")
            localized_names = dict(raw_names) if isinstance(raw_names, Mapping) else {}
            localized_names["ja-JP"] = name
            value["localized_names"] = localized_names
        description = localized_data.get("description")
        if isinstance(description, str) and description:
            value["description_ja_JP"] = description
            raw_descriptions = value.get("localized_descriptions")
            localized_descriptions = (
                dict(raw_descriptions)
                if isinstance(raw_descriptions, Mapping)
                else {}
            )
            localized_descriptions["ja-JP"] = description
            value["localized_descriptions"] = localized_descriptions
        result[asset] = value
    return result


def _validate_locale_overlay(
    payload: Mapping[str, Any], manifest: Mapping[str, Any], path: Path
) -> None:
    """Reject a locale file from a different schema, locale, or game build."""

    if payload.get("schema_version") != 1:
        raise ValueError(f"日本語カタログのschema_versionは1である必要があります: {path}")
    if payload.get("locale") != "ja-JP":
        raise ValueError(f"日本語カタログのlocaleはja-JPである必要があります: {path}")
    for field_name in ("catalog_id", "dedicated_server_build_id"):
        expected = manifest.get(field_name)
        actual = payload.get(field_name)
        if expected is not None and actual != expected:
            raise ValueError(
                f"日本語カタログの{field_name}がマニフェストと一致しません: "
                f"{actual!r} != {expected!r}"
            )


def _flagged_asset_ids(items: Any, key: str) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {
        str(item["asset"])
        for item in items
        if isinstance(item, dict)
        and item.get(key) is True
        and isinstance(item.get("asset"), str)
        and item["asset"]
    }


def _casefolded(values: Iterable[str]) -> frozenset[str]:
    return frozenset(value.casefold() for value in values if value)


def _folded_names(values: Mapping[str, str]) -> dict[str, str]:
    return {key.casefold(): value for key, value in values.items() if key}


def _short_skill_id(value: str) -> str:
    return value.rsplit("::", 1)[-1]


def _validated_selectable_characters(
    pals: Any,
    excluded_raw: Any,
    expected_count: Any,
    path: Path,
    *,
    required: bool,
) -> frozenset[str]:
    """Return build-pinned player-form CharacterIDs from PAK metadata.

    Positive ``ZukanIndex`` is the game's public-roster signal, but the same
    source table also gives that index to fourteen quest, summon, oil-rig and
    tower encounter rows.  Those exact build-audited runtime IDs are pinned in
    the manifest.  Prefix heuristics are deliberately not used: future IDs
    cannot silently change classification without a new build manifest.
    """

    if not isinstance(pals, list):
        if required:
            raise ValueError(f"通常個体カタログのpals配列が不正です: {path}")
        return frozenset()
    public_roster: dict[str, str] = {}
    for item in pals:
        if not isinstance(item, Mapping):
            continue
        character_id = item.get("asset")
        stats = item.get("stats")
        zukan_index = stats.get("zukan_index") if isinstance(stats, Mapping) else None
        if (
            isinstance(character_id, str)
            and character_id
            and isinstance(zukan_index, (int, float))
            and not isinstance(zukan_index, bool)
            and math.isfinite(float(zukan_index))
            and zukan_index > 0
        ):
            folded = character_id.casefold()
            if folded in public_roster and public_roster[folded] != character_id:
                if required:
                    raise ValueError(
                        "図鑑掲載CharacterIDが大文字小文字だけで重複しています: "
                        f"{public_roster[folded]}, {character_id} ({path})"
                    )
                continue
            public_roster[folded] = character_id

    if not public_roster:
        if required:
            raise ValueError(f"図鑑掲載CharacterIDがありません: {path}")
        return frozenset()
    if not isinstance(excluded_raw, list) or not excluded_raw:
        if required:
            raise ValueError(
                f"{NON_PLAYER_ROSTER_FIELD}は空でないJSON配列が必要です: {path}"
            )
        return frozenset()

    excluded: set[str] = set()
    invalid: list[Any] = []
    missing: list[str] = []
    duplicates: list[str] = []
    seen: set[str] = set()
    for raw_id in excluded_raw:
        if not isinstance(raw_id, str) or not raw_id.strip():
            invalid.append(raw_id)
            continue
        folded = raw_id.casefold()
        if folded in seen:
            duplicates.append(raw_id)
            continue
        seen.add(folded)
        canonical = public_roster.get(folded)
        if canonical is None:
            missing.append(raw_id)
            continue
        excluded.add(canonical)

    result = frozenset(set(public_roster.values()) - excluded)
    count_invalid = (
        isinstance(expected_count, bool)
        or not isinstance(expected_count, int)
        or expected_count < 1
        or len(result) != expected_count
    )
    if required and (invalid or duplicates or missing or count_invalid):
        details: list[str] = []
        if invalid:
            details.append("不正=" + ", ".join(repr(value) for value in invalid[:5]))
        if duplicates:
            details.append("重複=" + ", ".join(duplicates[:5]))
        if missing:
            details.append("図鑑外=" + ", ".join(missing[:5]))
        if count_invalid:
            details.append(f"件数={len(result)}（期待={expected_count!r}）")
        raise ValueError(
            "通常捕獲形CharacterIDを安全に分類できません: "
            + "; ".join(details)
            + f" ({path})"
        )
    return result


def _validated_learnsets(
    raw: Any,
    known_active_ids: Iterable[str],
    path: Path,
    *,
    required: bool,
) -> dict[str, tuple[Mapping[str, Any], ...]]:
    """Validate PAK-derived level/egg technique assignments.

    Every exposed technique must exist in the enabled Waza catalog and have a
    recognised source.  Invalid rows reject a versioned catalog instead of
    silently broadening a Pal's choices.
    """

    if not isinstance(raw, Mapping):
        if required:
            raise ValueError(f"技習得カタログのルートが不正です: {path}")
        return {}
    raw_learnsets = raw.get("learnset")
    if not isinstance(raw_learnsets, Mapping) or not raw_learnsets:
        if required:
            raise ValueError(f"技習得カタログにlearnsetがありません: {path}")
        return {}

    known_by_folded = {
        _short_skill_id(str(value)).casefold(): _short_skill_id(str(value))
        for value in known_active_ids
        if isinstance(value, str) and _short_skill_id(value)
    }
    result: dict[str, tuple[Mapping[str, Any], ...]] = {}
    errors: list[str] = []
    for character_id, items in raw_learnsets.items():
        if not isinstance(character_id, str) or not character_id.strip():
            errors.append(f"空のCharacterID: {character_id!r}")
            continue
        if not isinstance(items, list) or not items:
            errors.append(f"{character_id}: 空または配列でない習得表")
            continue
        validated: list[Mapping[str, Any]] = []
        for index, item in enumerate(items):
            if not isinstance(item, Mapping):
                errors.append(f"{character_id}[{index}]: オブジェクトでない行")
                continue
            raw_waza = item.get("WazaID")
            source = item.get("source")
            if not isinstance(raw_waza, str) or not _short_skill_id(raw_waza):
                errors.append(f"{character_id}[{index}]: WazaIDが不正")
                continue
            short = _short_skill_id(raw_waza)
            canonical = known_by_folded.get(short.casefold())
            if canonical is None:
                errors.append(f"{character_id}[{index}]: 未知のWazaID={short}")
                continue
            if source not in {"levelup", "egg"}:
                errors.append(f"{character_id}[{index}]: 未知のsource={source!r}")
                continue
            if source == "levelup":
                level = item.get("level")
                if isinstance(level, bool) or not isinstance(level, int) or level < 1:
                    errors.append(f"{character_id}[{index}]: levelが不正={level!r}")
                    continue
            elif "level" in item:
                errors.append(f"{character_id}[{index}]: egg行にlevelがあります")
                continue
            copied = dict(item)
            copied["WazaID"] = f"EPalWazaID::{canonical}"
            validated.append(copied)
        if validated:
            result[character_id] = tuple(validated)

    if required and errors:
        raise ValueError(
            "技習得カタログが不正です: " + "; ".join(errors[:8]) + f" ({path})"
        )
    return result


def _validated_safe_universal_active_skills(
    raw: Any,
    known_active_ids: Iterable[str],
) -> tuple[frozenset[str], tuple[str, ...]]:
    """Validate the build-audited universal technique allowlist.

    This contract is intentionally independent from the complete active-skill
    catalog.  A newly discovered game ID must not become a mass-learned skill
    merely because it has a harmless-looking name.  Any malformed, duplicate,
    or unknown entry invalidates the whole allowlist so callers fail closed.
    """

    if not isinstance(raw, list) or not raw:
        return frozenset(), (
            f"カタログマニフェストの{SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD}は"
            "空でないJSON配列が必要です",
        )

    known_by_folded = {
        _short_skill_id(str(value)).casefold(): _short_skill_id(str(value))
        for value in known_active_ids
        if isinstance(value, str) and _short_skill_id(value)
    }
    result: set[str] = set()
    seen: set[str] = set()
    invalid_indexes: list[int] = []
    duplicates: list[str] = []
    unknown: list[str] = []
    for index, value in enumerate(raw):
        if not isinstance(value, str) or not value.strip():
            invalid_indexes.append(index)
            continue
        short = _short_skill_id(value.strip())
        folded = short.casefold()
        if not short:
            invalid_indexes.append(index)
            continue
        if folded in seen:
            duplicates.append(short)
            continue
        seen.add(folded)
        canonical = known_by_folded.get(folded)
        if canonical is None:
            unknown.append(short)
            continue
        result.add(canonical)

    errors: list[str] = []
    if invalid_indexes:
        errors.append(
            f"{SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD}に空文字列または文字列以外が"
            f"あります: index={invalid_indexes[:5]}"
        )
    if duplicates:
        errors.append(
            f"{SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD}に重複IDがあります: "
            + ", ".join(duplicates[:5])
        )
    if unknown:
        errors.append(
            f"{SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD}にskills.jsonに存在しないIDが"
            "あります: "
            + ", ".join(unknown[:5])
        )
    if errors:
        return frozenset(), tuple(errors)
    return frozenset(result), ()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class CatalogAudit:
    """Integrity and game-build result for one bundled catalog."""

    catalog_id: str | None
    palworld_version: str | None
    expected_server_build_id: str | None
    detected_server_build_id: str | None
    actual_counts: Mapping[str, int]
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    manifest_path: Path | None = None
    appmanifest_path: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "catalog_id": self.catalog_id,
            "palworld_version": self.palworld_version,
            "expected_server_build_id": self.expected_server_build_id,
            "detected_server_build_id": self.detected_server_build_id,
            "actual_counts": dict(self.actual_counts),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "manifest_path": str(self.manifest_path) if self.manifest_path else None,
            "appmanifest_path": (
                str(self.appmanifest_path) if self.appmanifest_path else None
            ),
        }


@dataclass(frozen=True, slots=True)
class GameDataCatalog:
    """Known save-compatible identifiers and 1.0 passive classifications."""

    character_ids: frozenset[str]
    passive_skill_ids: frozenset[str]
    active_skill_ids: frozenset[str]
    characters_path: Path | None = None
    skills_path: Path | None = None
    learnset_path: Path | None = None
    character_names: Mapping[str, str] = field(default_factory=dict)
    passive_skill_names: Mapping[str, str] = field(default_factory=dict)
    active_skill_names: Mapping[str, str] = field(default_factory=dict)
    character_metadata: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    passive_skill_metadata: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    active_skill_metadata: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    element_ids: frozenset[str] = frozenset()
    learnsets: Mapping[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)
    pal_character_ids: frozenset[str] = frozenset()
    selectable_character_ids: frozenset[str] = frozenset()
    displayable_passive_ids: frozenset[str] = frozenset()
    world_tree_passive_ids: frozenset[str] = frozenset()
    mutation_passive_ids: frozenset[str] = frozenset()
    pal_exp_totals: Mapping[int, int] = field(default_factory=dict)
    manifest: Mapping[str, Any] = field(default_factory=dict)
    manifest_path: Path | None = None
    _character_ids_folded: frozenset[str] = field(init=False, repr=False)
    _character_ids_by_folded: Mapping[str, str] = field(init=False, repr=False)
    _passive_ids_folded: frozenset[str] = field(init=False, repr=False)
    _active_ids_folded: frozenset[str] = field(init=False, repr=False)
    _world_tree_ids_folded: frozenset[str] = field(init=False, repr=False)
    _mutation_ids_folded: frozenset[str] = field(init=False, repr=False)
    _character_names_folded: Mapping[str, str] = field(init=False, repr=False)
    _passive_names_folded: Mapping[str, str] = field(init=False, repr=False)
    _active_names_folded: Mapping[str, str] = field(init=False, repr=False)
    _learnsets_folded: Mapping[str, tuple[Mapping[str, Any], ...]] = field(
        init=False, repr=False
    )
    _character_metadata_folded: Mapping[str, Mapping[str, Any]] = field(
        init=False, repr=False
    )
    _passive_metadata_folded: Mapping[str, Mapping[str, Any]] = field(
        init=False, repr=False
    )
    _active_metadata_folded: Mapping[str, Mapping[str, Any]] = field(
        init=False, repr=False
    )

    def __post_init__(self) -> None:
        for name in (
            "character_ids",
            "passive_skill_ids",
            "active_skill_ids",
            "pal_character_ids",
            "selectable_character_ids",
            "displayable_passive_ids",
            "world_tree_passive_ids",
            "mutation_passive_ids",
            "element_ids",
        ):
            object.__setattr__(self, name, frozenset(getattr(self, name)))
        object.__setattr__(
            self, "_character_ids_folded", _casefolded(self.character_ids)
        )
        object.__setattr__(
            self,
            "_character_ids_by_folded",
            {value.casefold(): value for value in self.character_ids},
        )
        object.__setattr__(
            self, "_passive_ids_folded", _casefolded(self.passive_skill_ids)
        )
        object.__setattr__(
            self, "_active_ids_folded", _casefolded(self.active_skill_ids)
        )
        object.__setattr__(
            self, "_world_tree_ids_folded", _casefolded(self.world_tree_passive_ids)
        )
        object.__setattr__(
            self, "_mutation_ids_folded", _casefolded(self.mutation_passive_ids)
        )
        object.__setattr__(
            self, "_character_names_folded", _folded_names(self.character_names)
        )
        object.__setattr__(
            self, "_passive_names_folded", _folded_names(self.passive_skill_names)
        )
        object.__setattr__(
            self, "_active_names_folded", _folded_names(self.active_skill_names)
        )
        # Unreal FName identifiers are case-insensitive.  The source level and
        # egg tables contain four casing-only key pairs (for example
        # Boss_Anubis/BOSS_Anubis); merge their rows rather than letting one
        # table overwrite the other.
        learnsets_grouped: dict[str, list[Mapping[str, Any]]] = {}
        for key, value in self.learnsets.items():
            folded = key.casefold()
            learnsets_grouped.setdefault(folded, []).extend(value)
        object.__setattr__(
            self,
            "_learnsets_folded",
            {key: tuple(value) for key, value in learnsets_grouped.items()},
        )
        object.__setattr__(
            self,
            "_character_metadata_folded",
            {key.casefold(): value for key, value in self.character_metadata.items()},
        )
        object.__setattr__(
            self,
            "_passive_metadata_folded",
            {key.casefold(): value for key, value in self.passive_skill_metadata.items()},
        )
        object.__setattr__(
            self,
            "_active_metadata_folded",
            {key.casefold(): value for key, value in self.active_skill_metadata.items()},
        )

    @classmethod
    def from_directory(cls, directory: str | Path | None = None) -> "GameDataCatalog":
        return load_game_data_catalog(directory)

    @property
    def catalog_id(self) -> str | None:
        value = self.manifest.get("catalog_id")
        return str(value) if value is not None else None

    @property
    def palworld_version(self) -> str | None:
        value = self.manifest.get("palworld_version")
        return str(value) if value is not None else None

    @property
    def expected_server_build_id(self) -> str | None:
        value = self.manifest.get("dedicated_server_build_id")
        return str(value) if value is not None else None

    @property
    def official_roster_count(self) -> int | None:
        value = self.manifest.get("official_roster_count")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def selectable_character_count(self) -> int | None:
        """Return the build-audited count of player-selectable Pal forms.

        This is intentionally distinct from ``official_roster_count``.  The
        latter follows the public 1.0 roster announcement (287), whereas the
        save-compatible picker also exposes two legitimate alternate forms
        present in the installed build (289 total).
        """

        value = self.manifest.get(SELECTABLE_CHARACTER_COUNT_FIELD)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def max_level(self) -> int | None:
        value = self.manifest.get("max_level")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def pal_total_exp(self, level: int) -> int | None:
        """Return the cumulative Pal EXP threshold for ``level`` when known."""

        if isinstance(level, bool) or not isinstance(level, int) or level < 1:
            raise ValueError("levelは1以上の整数で指定してください")
        return self.pal_exp_totals.get(level)

    @property
    def max_pal_exp(self) -> int | None:
        """Return the build's maximum effective Pal EXP threshold."""

        max_level = self.max_level
        if max_level is not None:
            return self.pal_exp_totals.get(max_level)
        return max(self.pal_exp_totals.values(), default=None)

    @property
    def safe_universal_active_skill_ids(self) -> frozenset[str]:
        """Return only the manifest-pinned, build-audited universal skills.

        The accessor deliberately returns an empty set if a caller constructs
        a catalog with a missing or invalid contract.  Normal save sessions
        additionally require :meth:`audit` to succeed before replacement.
        """

        values, _errors = _validated_safe_universal_active_skills(
            self.manifest.get(SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD),
            self.active_skill_ids,
        )
        return values

    @property
    def counts(self) -> dict[str, int]:
        return {
            "characters": len(self.character_ids),
            "pal_characters": len(self.pal_character_ids),
            "selectable_characters": len(self.selectable_character_ids),
            "passives": len(self.passive_skill_ids),
            "selectable_passives": len(self.selectable_passive_skill_ids),
            "displayable_passives": len(self.displayable_passive_ids),
            "active_skills": len(self.active_skill_ids),
            "world_tree_passives": len(self.world_tree_passive_ids),
            "mutation_passives": len(self.mutation_passive_ids),
            "elements": len(self.element_ids),
            "learnset_characters": len(self.learnsets),
        }

    def is_known_character(self, value: str) -> bool:
        return value.casefold() in self._character_ids_folded

    def canonical_character_id(self, value: str) -> str | None:
        """Return catalog spelling for a case-insensitive CharacterID."""

        if not isinstance(value, str) or not value:
            return None
        return self._character_ids_by_folded.get(value.casefold())

    def is_selectable_character(self, value: str) -> bool:
        canonical = self.canonical_character_id(value)
        return canonical in self.selectable_character_ids if canonical else False

    def is_pal_character(self, value: str) -> bool:
        canonical = self.canonical_character_id(value)
        return canonical in self.pal_character_ids if canonical else False

    def is_known_passive(self, value: str) -> bool:
        return _short_skill_id(value).casefold() in self._passive_ids_folded

    def is_known_active(self, value: str) -> bool:
        return _short_skill_id(value).casefold() in self._active_ids_folded

    def is_world_tree_passive(self, value: str) -> bool:
        return _short_skill_id(value).casefold() in self._world_tree_ids_folded

    def is_mutation_passive(self, value: str) -> bool:
        return _short_skill_id(value).casefold() in self._mutation_ids_folded

    def passive_skill_class(self, value: str) -> str:
        """Classify one passive by its game DataTable assignment source.

        The four ``add_*`` flags describe where a visible passive is assigned,
        not whether its effect can run on another species.  All five visible
        classes are valid picker choices; ``SortNotDisplayable`` rows are
        internal partner/status implementation details and remain
        preservation-only.
        """

        if not self.is_known_passive(value):
            return PASSIVE_CLASS_UNKNOWN
        metadata = self.passive_data(value)
        if not isinstance(metadata, Mapping):
            return PASSIVE_CLASS_UNKNOWN
        category = metadata.get("category")
        if category == "EPalPassiveCategory::SortNotDisplayable":
            return PASSIVE_CLASS_INTERNAL
        if category != "EPalPassiveCategory::SortDisplayable":
            return PASSIVE_CLASS_UNKNOWN
        flags = {
            PASSIVE_CLASS_NORMAL: metadata.get("add_pal") is True,
            PASSIVE_CLASS_RARE: metadata.get("add_rare_pal") is True,
            PASSIVE_CLASS_WORLD_TREE: metadata.get("add_world_tree_pal") is True,
            PASSIVE_CLASS_MUTATION: metadata.get("add_mutation_pal") is True,
        }
        enabled = [name for name, selected in flags.items() if selected]
        if len(enabled) > 1:
            return PASSIVE_CLASS_UNKNOWN
        return enabled[0] if enabled else PASSIVE_CLASS_LIMITED

    @property
    def selectable_passive_skill_ids(self) -> frozenset[str]:
        """Return only visible, well-classified passives.

        Species restrictions are not invented: Palworld's passive table has
        assignment-source flags but no field that limits effect execution to a
        CharacterID.  Rare, World Tree, mutation and limited/legendary traits
        therefore remain selectable and are labelled by source in the UI.
        """

        return frozenset(
            value
            for value in self.displayable_passive_ids
            if self.passive_skill_class(value) in SELECTABLE_PASSIVE_CLASSES
        )

    def passive_skill_ids_for_character(self, character_id: str) -> frozenset[str]:
        """Return the visible passive choices usable by a Pal.

        ``character_id`` is accepted for a stable per-character UI contract;
        current game metadata does not define a species-level passive-effect
        restriction. Every catalog-known Pal form therefore receives the same
        115 visible choices, while unknown/non-Pal CharacterIDs fail closed and
        hidden implementation passives are never offered as new values.
        """

        canonical = self.canonical_character_id(character_id)
        if canonical is None:
            return frozenset()
        # A full, build-bound catalog distinguishes Pal save forms from human
        # and other internal CharacterIDs.  Keep tiny hand-constructed test
        # catalogs source-compatible when that optional classification is
        # absent, but never let JSON import bypass the WPF's Pal-only gate.
        if self.pal_character_ids and canonical not in self.pal_character_ids:
            return frozenset()
        return self.selectable_passive_skill_ids

    def character_name(self, value: str) -> str | None:
        return self._character_names_folded.get(value.casefold())

    def passive_name(self, value: str) -> str | None:
        return self._passive_names_folded.get(_short_skill_id(value).casefold())

    def active_name(self, value: str) -> str | None:
        return self._active_names_folded.get(_short_skill_id(value).casefold())

    def character_data(self, value: str) -> Mapping[str, Any] | None:
        return self._character_metadata_folded.get(value.casefold())

    def passive_data(self, value: str) -> Mapping[str, Any] | None:
        return self._passive_metadata_folded.get(_short_skill_id(value).casefold())

    def active_data(self, value: str) -> Mapping[str, Any] | None:
        return self._active_metadata_folded.get(_short_skill_id(value).casefold())

    def learnset(self, character_id: str) -> tuple[Mapping[str, Any], ...]:
        if not isinstance(character_id, str) or not character_id:
            return ()
        return self._learnsets_folded.get(character_id.casefold(), ())

    def is_in_learnset(self, character_id: str, active_skill_id: str) -> bool:
        wanted = _short_skill_id(active_skill_id).casefold()
        return any(
            _short_skill_id(str(item.get("WazaID", ""))).casefold() == wanted
            for item in self.learnset(character_id)
        )

    def active_skill_ids_for_character(
        self,
        character_id: str,
        *,
        include_universal: bool = True,
    ) -> frozenset[str]:
        """Return only techniques proven usable by this CharacterID.

        The result is the PAK-derived level/egg learnset plus the manifest's
        explicit build-audited universal technique allowlist.  A special or
        ``Unique_*`` technique enters the result only through this exact
        CharacterID's learnset; merely existing in ``skills.json`` never makes
        it universal. Unknown CharacterIDs fail closed with an empty set.
        """

        return frozenset(
            self.active_skill_details_for_character(
                character_id,
                include_universal=include_universal,
            )
        )

    def active_skill_details_for_character(
        self,
        character_id: str,
        *,
        include_universal: bool = True,
    ) -> Mapping[str, Mapping[str, Any]]:
        """Return technique compatibility plus its auditable provenance.

        ``sources`` contains ``levelup``, ``egg`` and/or ``universal``.
        ``learn_levels`` retains every PAK level row rather than guessing a
        single value when duplicate rows exist.  The mapping is presentation
        metadata only; save IDs remain the map keys.
        """

        canonical = self.canonical_character_id(character_id)
        if canonical is None:
            return {}
        if self.pal_character_ids and canonical not in self.pal_character_ids:
            return {}
        source_sets: dict[str, set[str]] = {}
        level_sets: dict[str, set[int]] = {}
        if include_universal:
            for skill_id in self.safe_universal_active_skill_ids:
                source_sets.setdefault(skill_id, set()).add("universal")
        for item in self.learnset(canonical):
            value = item.get("WazaID") if isinstance(item, Mapping) else None
            if not isinstance(value, str) or not self.is_known_active(value):
                continue
            skill_id = _short_skill_id(value)
            source = item.get("source")
            if source in {"levelup", "egg"}:
                source_sets.setdefault(skill_id, set()).add(str(source))
            level = item.get("level")
            if (
                source == "levelup"
                and isinstance(level, int)
                and not isinstance(level, bool)
                and level >= 1
            ):
                level_sets.setdefault(skill_id, set()).add(level)

        source_order = {"levelup": 0, "egg": 1, "universal": 2}
        result: dict[str, Mapping[str, Any]] = {}
        for skill_id, sources in sorted(
            source_sets.items(), key=lambda item: item[0].casefold()
        ):
            ordered_sources = sorted(
                sources,
                key=lambda value: (source_order.get(value, 99), value),
            )
            learn_levels = sorted(level_sets.get(skill_id, ()))
            first_level = learn_levels[0] if learn_levels else None
            universal = "universal" in sources
            result[skill_id] = {
                "sources": ordered_sources,
                "learn_levels": learn_levels,
                "first_learn_level": first_level,
                # Singular aliases keep the WPF bridge simple while the
                # plural fields retain every auditable PAK source/level.
                "source": ordered_sources[0],
                "level": first_level,
                "universal": universal,
                "universally_usable": universal,
            }
        return result

    def mastered_skill_ids_for_character(
        self, character_id: str
    ) -> frozenset[str]:
        """Mastered-technique picker uses the same proven compatibility set."""

        return self.active_skill_ids_for_character(character_id)

    def base_work_suitability(self, character_id: str) -> dict[str, int]:
        """Return the catalog base ranks for one Pal, excluding all bonuses."""

        metadata = self.character_data(character_id) or {}
        raw = metadata.get("work_suitabilities")
        if not isinstance(raw, Mapping):
            return {}
        result: dict[str, int] = {}
        for work_type, rank in raw.items():
            if isinstance(rank, bool) or not isinstance(rank, (int, float)):
                continue
            if (
                str(work_type) in WORK_SUITABILITY_IDS
                and float(rank).is_integer()
                and rank >= 0
            ):
                result[str(work_type)] = int(rank)
        return result

    def passive_work_suitability_bonus(
        self, passive_ids: Iterable[str]
    ) -> dict[str, int]:
        """Calculate this Pal's self-targeted work-rank passive bonuses.

        The asset suffix alone is not sufficient in 1.0: for example Ranch
        Master ends in ``_2`` but its actual effect type targets MonsterFarm
        and its effect value is +2.  Reading the effect pair preserves that
        distinction and also supports future catalog additions.  BaseCamp aura
        effects are intentionally excluded because they target other workers.
        """

        prefix = "EPalPassiveSkillEffectType::WorkSuitabilityAddRank_"
        self_target = "EPalPassiveSkillEffectTargetType::ToSelf"
        result: dict[str, int] = {}
        seen: set[str] = set()
        for passive_id in passive_ids:
            folded_id = _short_skill_id(str(passive_id)).casefold()
            if folded_id in seen:
                continue
            seen.add(folded_id)
            metadata = self.passive_data(str(passive_id)) or {}
            for index in range(1, 5):
                effect_type = metadata.get(f"efftype{index}")
                effect_value = metadata.get(f"effect{index}")
                target_type = metadata.get(f"target_type{index}")
                if not isinstance(effect_type, str) or not effect_type.startswith(prefix):
                    continue
                # Aura passives target other workers and depend on BaseCamp
                # membership; they must never be baked into this Pal's raw rank.
                if target_type != self_target:
                    continue
                if isinstance(effect_value, bool) or not isinstance(
                    effect_value, (int, float)
                ):
                    continue
                if (
                    not math.isfinite(float(effect_value))
                    or not float(effect_value).is_integer()
                    or effect_value <= 0
                ):
                    continue
                work_type = effect_type[len(prefix) :]
                if work_type in WORK_SUITABILITY_IDS:
                    result[work_type] = result.get(work_type, 0) + int(effect_value)
        return result

    def effective_work_suitability(
        self,
        character_id: str,
        passive_ids: Iterable[str],
        added_ranks: Mapping[str, int],
    ) -> dict[str, int]:
        """Return all 13 effective ranks, capped to Palworld's 0..10 range.

        Condensation's game-side boost is intentionally not baked into the
        stored/UI value.  The editable value is the stable sum of catalog base,
        save-stored addition, and self-targeted passive effects.
        """

        base = self.base_work_suitability(character_id)
        passive = self.passive_work_suitability_bonus(passive_ids)
        return {
            key: max(
                0,
                min(
                    10,
                    base.get(key, 0)
                    + int(added_ranks.get(key, 0))
                    + passive.get(key, 0),
                ),
            )
            for key in WORK_SUITABILITY_ORDER
        }

    def audit(self, search_start: str | Path | None = None) -> CatalogAudit:
        directory = self.characters_path.parent if self.characters_path else None
        return audit_game_data_catalog(directory, search_start=search_start)

    # Descriptive aliases retained for existing GUI/tests.
    is_known_character_id = is_known_character
    is_known_passive_skill = is_known_passive
    is_known_active_skill = is_known_active


def load_game_data_catalog(
    directory: str | Path | None = None,
    *,
    characters_path: str | Path | None = None,
    skills_path: str | Path | None = None,
) -> GameDataCatalog:
    """Load all ID sets plus Palworld 1.0 passive metadata."""

    base = _resolve_game_data_dir(directory)
    character_file = Path(characters_path) if characters_path else base / "characters.json"
    skill_file = Path(skills_path) if skills_path else base / "skills.json"
    manifest_file = base / CATALOG_MANIFEST
    locale_file = base / JA_JP_CATALOG
    learnset_file = base / "pals_learnset.json"
    pal_exp_file = base / "pal_exp_table.json"

    characters = _read_object(character_file)
    skills = _read_object(skill_file)
    manifest = _read_object(manifest_file) if manifest_file.is_file() else {}
    locale_payload = _read_object(locale_file) if locale_file.is_file() else {}
    if locale_payload:
        _validate_locale_overlay(locale_payload, manifest, locale_file)
    pals = characters.get("pals")
    npcs = characters.get("npcs")
    passives = skills.get("passives")
    active = skills.get("skills")
    elements = skills.get("elements")
    localized_characters = _localized_entries(locale_payload, "characters")
    localized_passives = _localized_entries(locale_payload, "passives")
    localized_active = _localized_entries(locale_payload, "active_skills")
    learnset_payload = _read_object(learnset_file) if learnset_file.is_file() else {}
    pal_exp_totals: dict[int, int] = {}
    if manifest_file.is_file():
        max_level = manifest.get("max_level")
        if isinstance(max_level, bool) or not isinstance(max_level, int) or max_level < 1:
            raise ValueError(
                f"バージョン付きカタログのmax_levelは1以上の整数が必要です: "
                f"{manifest_file}"
            )
        if not pal_exp_file.is_file():
            raise ValueError(
                f"バージョン付きカタログにpal_exp_table.jsonがありません: {pal_exp_file}"
            )
        pal_exp_totals = _validated_pal_exp_totals(
            _read_object(pal_exp_file), max_level, pal_exp_file
        )
    elif pal_exp_file.is_file():
        # Unversioned development fixtures may still opt into progression
        # data.  Validate every contiguous numeric row in that case.  Legacy
        # ID-only fixtures without an EXP file remain supported.
        pal_exp_payload = _read_object(pal_exp_file)
        numeric_levels = [
            int(key)
            for key in pal_exp_payload
            if isinstance(key, str) and key.isdecimal() and int(key) >= 1
        ]
        if not numeric_levels:
            raise ValueError(
                f"パル経験値テーブルにレベル1以上の行がありません: {pal_exp_file}"
            )
        pal_exp_totals = _validated_pal_exp_totals(
            pal_exp_payload, max(numeric_levels), pal_exp_file
        )
    character_ids = _asset_ids(pals) | _asset_ids(npcs)
    passive_ids = _asset_ids(passives)
    active_ids = _asset_ids(active)
    if not character_ids:
        raise ValueError(f"キャラクターのアセットIDが見つかりません: {character_file}")
    if not passive_ids:
        raise ValueError(f"パッシブスキルのアセットIDが見つかりません: {skill_file}")
    if not active_ids:
        raise ValueError(f"アクティブスキルのアセットIDが見つかりません: {skill_file}")

    # Minimal development fixtures may carry only progression limits.  The
    # full compatibility contracts become mandatory once a catalog_id binds
    # the data to a concrete game build.
    versioned = isinstance(manifest.get("catalog_id"), str) and bool(
        str(manifest.get("catalog_id")).strip()
    )
    learnsets = _validated_learnsets(
        learnset_payload,
        active_ids,
        learnset_file,
        required=versioned,
    )
    selectable_character_ids = _validated_selectable_characters(
        pals,
        manifest.get(NON_PLAYER_ROSTER_FIELD),
        manifest.get(SELECTABLE_CHARACTER_COUNT_FIELD),
        character_file,
        required=versioned,
    )

    character_names = _asset_names(pals)
    character_names.update(_asset_names(npcs))
    character_metadata = _asset_objects(pals)
    for asset, metadata in _asset_objects(npcs).items():
        character_metadata.setdefault(asset, metadata)
    character_names = _localized_names(character_names, localized_characters)
    character_metadata = _localized_metadata(
        character_metadata, localized_characters
    )
    pal_character_ids = frozenset(
        str(item["asset"])
        for item in (pals if isinstance(pals, list) else [])
        if isinstance(item, Mapping)
        and isinstance(item.get("asset"), str)
        and item["asset"]
        and isinstance(item.get("scaling"), Mapping)
        and all(
            isinstance(item["scaling"].get(key), (int, float))
            and not isinstance(item["scaling"].get(key), bool)
            and math.isfinite(float(item["scaling"][key]))
            and item["scaling"][key] > 0
            for key in ("hp", "attack", "defense")
        )
    )
    passive_names = _localized_names(_asset_names(passives), localized_passives)
    active_names = _localized_names(_asset_names(active), localized_active)
    passive_metadata = _localized_metadata(
        _asset_objects(passives), localized_passives
    )
    active_metadata = _localized_metadata(_asset_objects(active), localized_active)
    displayable = {
        str(item["asset"])
        for item in (passives if isinstance(passives, list) else [])
        if isinstance(item, dict)
        and item.get("category") == "EPalPassiveCategory::SortDisplayable"
        and isinstance(item.get("asset"), str) and item["asset"]
    }

    return GameDataCatalog(
        character_ids=frozenset(character_ids),
        passive_skill_ids=frozenset(passive_ids),
        active_skill_ids=frozenset(active_ids),
        characters_path=character_file.resolve(),
        skills_path=skill_file.resolve(),
        learnset_path=learnset_file.resolve() if learnset_file.is_file() else None,
        character_names=character_names,
        passive_skill_names=passive_names,
        active_skill_names=active_names,
        character_metadata=character_metadata,
        passive_skill_metadata=passive_metadata,
        active_skill_metadata=active_metadata,
        element_ids=frozenset(
            str(item["name"])
            for item in (elements if isinstance(elements, list) else [])
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and item["name"]
        ),
        learnsets=learnsets,
        pal_character_ids=pal_character_ids,
        selectable_character_ids=selectable_character_ids,
        displayable_passive_ids=frozenset(displayable),
        world_tree_passive_ids=frozenset(_flagged_asset_ids(passives, "add_world_tree_pal")),
        mutation_passive_ids=frozenset(_flagged_asset_ids(passives, "add_mutation_pal")),
        pal_exp_totals=pal_exp_totals,
        manifest=manifest,
        manifest_path=manifest_file.resolve() if manifest_file.is_file() else None,
    )


def _candidate_appmanifests(search_start: str | Path | None) -> Iterable[Path]:
    starts = (
        [Path(search_start)]
        if search_start is not None
        else [_default_game_data_dir(), Path.cwd()]
    )
    seen: set[Path] = set()
    for start in starts:
        current = start.resolve()
        if current.is_file():
            current = current.parent
        for ancestor in (current, *current.parents):
            candidates = (
                ancestor / f"appmanifest_{PALSERVER_APP_ID}.acf",
                ancestor / "steamapps" / f"appmanifest_{PALSERVER_APP_ID}.acf",
            )
            for candidate in candidates:
                if candidate not in seen:
                    seen.add(candidate)
                    yield candidate


def detect_steam_server_build(
    search_start: str | Path | None = None,
) -> tuple[str | None, Path | None]:
    """Return the installed dedicated-server build ID when locally discoverable."""

    for path in _candidate_appmanifests(search_start):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r'"buildid"\s+"(\d+)"', text)
        if match:
            return match.group(1), path.resolve()
    return None, None


def audit_game_data_catalog(
    directory: str | Path | None = None,
    *,
    search_start: str | Path | None = None,
) -> CatalogAudit:
    """Verify catalog hashes, section counts, and the installed Steam build."""

    base = _resolve_game_data_dir(directory)
    manifest_path = base / CATALOG_MANIFEST
    errors: list[str] = []
    warnings: list[str] = []
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest = _read_object(manifest_path)
        except ValueError as exc:
            errors.append(str(exc))
    else:
        errors.append(f"カタログマニフェストが見つかりません: {manifest_path}")

    if manifest.get("schema_version") != 1:
        errors.append("カタログマニフェストのschema_versionは1である必要があります")
    for required_text in (
        "catalog_id",
        "palworld_version",
        "dedicated_server_build_id",
    ):
        value = manifest.get(required_text)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"カタログマニフェストの{required_text}は空でない文字列が必要です")
    if manifest.get("palworld_version") != "1.0":
        errors.append("カタログマニフェストのpalworld_versionは1.0である必要があります")
    build_id = manifest.get("dedicated_server_build_id")
    if isinstance(build_id, str) and not build_id.isdecimal():
        errors.append("カタログマニフェストのdedicated_server_build_idは数字のみ指定できます")
    if str(manifest.get("dedicated_server_app_id", "")) != PALSERVER_APP_ID:
        errors.append(
            f"カタログマニフェストのdedicated_server_app_idは{PALSERVER_APP_ID}である必要があります"
        )
    for required_integer in (
        "official_roster_count",
        SELECTABLE_CHARACTER_COUNT_FIELD,
        "max_level",
    ):
        value = manifest.get(required_integer)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            errors.append(
                f"カタログマニフェストの{required_integer}は正の整数である必要があります"
            )

    actual_counts: dict[str, int] = {}
    files = manifest.get("files", {}) if isinstance(manifest, dict) else {}
    if not isinstance(files, dict):
        errors.append("カタログマニフェストのfilesはオブジェクト形式である必要があります")
        files = {}
    for required_filename in REQUIRED_CATALOG_FILES:
        if required_filename not in files:
            errors.append(
                f"カタログマニフェストに必須ファイル項目がありません: {required_filename}"
            )

    ordered_files = list(REQUIRED_CATALOG_FILES)
    ordered_files.extend(
        str(filename) for filename in files if str(filename) not in ordered_files
    )
    for filename in ordered_files:
        filename_path = Path(filename)
        if (
            filename_path.is_absolute()
            or filename_path.name != filename
            or filename in {".", ".."}
        ):
            errors.append(f"安全でないカタログマニフェストのファイル名です: {filename!r}")
            continue
        expected = files.get(filename)
        path = base / str(filename)
        if not path.is_file():
            errors.append(f"カタログファイルが見つかりません: {path}")
            continue
        if not isinstance(expected, dict):
            errors.append(f"{filename}のカタログマニフェスト項目はオブジェクト形式が必要です")
            expected = {}
        expected_hash = str(expected.get("sha256", "")).casefold()
        actual_hash = _sha256_file(path)
        if not _SHA256_PATTERN.fullmatch(expected_hash):
            errors.append(f"{filename}のカタログマニフェストSHA-256がないか無効です")
        elif actual_hash != expected_hash:
            errors.append(
                f"{filename}のSHA-256が一致しません: {actual_hash} != {expected_hash}"
            )
        sections = expected.get("sections", {})
        required_sections = {
            "characters.json": ("pals", "npcs"),
            "skills.json": ("passives", "skills"),
            JA_JP_CATALOG: ("characters", "passives", "active_skills"),
        }.get(filename, ())
        if required_sections and not isinstance(sections, dict):
            errors.append(f"{filename}のカタログマニフェストsectionsはオブジェクト形式が必要です")
            sections = {}
        for required_section in required_sections:
            expected_count = sections.get(required_section) if isinstance(sections, dict) else None
            if (
                isinstance(expected_count, bool)
                or not isinstance(expected_count, int)
                or expected_count < 0
            ):
                errors.append(
                    f"カタログマニフェストの件数がないか無効です: "
                    f"{filename}:{required_section}"
                )
        if isinstance(sections, dict) and sections:
            try:
                payload = _read_object(path)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            for section, expected_count in sections.items():
                if isinstance(expected_count, bool) or not isinstance(expected_count, int):
                    continue
                value = payload.get(section)
                actual = len(value) if isinstance(value, (list, dict)) else -1
                key = f"{filename}:{section}"
                actual_counts[key] = actual
                if actual != expected_count:
                    errors.append(
                        f"{key}の件数が一致しません: {actual} != {expected_count}"
                    )

    known_active_ids: set[str] = set()
    skills_path = base / "skills.json"
    if skills_path.is_file():
        try:
            known_active_ids = _asset_ids(_read_object(skills_path).get("skills"))
        except ValueError:
            # The catalog-file loop above already reports the parse failure.
            pass
    _safe_skills, safe_skill_errors = _validated_safe_universal_active_skills(
        manifest.get(SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD),
        known_active_ids,
    )
    errors.extend(safe_skill_errors)

    characters_path = base / "characters.json"
    learnset_path = base / "pals_learnset.json"
    if characters_path.is_file():
        try:
            characters_payload = _read_object(characters_path)
            _validated_selectable_characters(
                characters_payload.get("pals"),
                manifest.get(NON_PLAYER_ROSTER_FIELD),
                manifest.get(SELECTABLE_CHARACTER_COUNT_FIELD),
                characters_path,
                required=True,
            )
        except ValueError as exc:
            errors.append(str(exc))
    if learnset_path.is_file() and known_active_ids:
        try:
            _validated_learnsets(
                _read_object(learnset_path),
                known_active_ids,
                learnset_path,
                required=True,
            )
        except ValueError as exc:
            errors.append(str(exc))

    detected_build, appmanifest_path = detect_steam_server_build(search_start or base)
    expected_build_raw = manifest.get("dedicated_server_build_id")
    expected_build = str(expected_build_raw) if expected_build_raw is not None else None
    if detected_build is None:
        errors.append("インストール済みPalServerのSteamビルドを検出できません")
    elif expected_build and detected_build != expected_build:
        errors.append(
            "カタログとサーバービルドが一致しません: "
            f"カタログ={expected_build}, インストール済み={detected_build}"
        )

    return CatalogAudit(
        catalog_id=str(manifest.get("catalog_id")) if manifest.get("catalog_id") else None,
        palworld_version=(
            str(manifest.get("palworld_version"))
            if manifest.get("palworld_version") is not None
            else None
        ),
        expected_server_build_id=expected_build,
        detected_server_build_id=detected_build,
        actual_counts=actual_counts,
        errors=tuple(errors),
        warnings=tuple(warnings),
        manifest_path=manifest_path.resolve() if manifest_path.exists() else None,
        appmanifest_path=appmanifest_path,
    )


load_catalog = load_game_data_catalog


__all__ = [
    "CATALOG_MANIFEST",
    "CatalogAudit",
    "GameDataCatalog",
    "NON_PLAYER_ROSTER_FIELD",
    "PASSIVE_CLASS_INTERNAL",
    "PASSIVE_CLASS_LIMITED",
    "PASSIVE_CLASS_MUTATION",
    "PASSIVE_CLASS_NORMAL",
    "PASSIVE_CLASS_RARE",
    "PASSIVE_CLASS_UNKNOWN",
    "PASSIVE_CLASS_WORLD_TREE",
    "SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD",
    "SELECTABLE_CHARACTER_COUNT_FIELD",
    "SELECTABLE_PASSIVE_CLASSES",
    "WORK_SUITABILITY_IDS",
    "WORK_SUITABILITY_ORDER",
    "audit_game_data_catalog",
    "detect_steam_server_build",
    "load_catalog",
    "load_game_data_catalog",
]
