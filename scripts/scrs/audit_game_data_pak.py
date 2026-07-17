"""Audit bundled editor data against an installed Palworld server PAK.

This is intentionally an audit tool, not a best-effort generator.  A catalog
must not be relabelled as a newer build unless every editable data set that can
be represented by the editor is proven equivalent to the installed PAK.

The script uses repak for selective extraction and UAssetGUI for DataTable
conversion.  It compares character IDs and editable stats, passive IDs, active
skill fields, learnsets, EXP, friendship ranks, Japanese source asset hashes,
and every icon used by the public roster.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ENGINE_VERSION = "VER_UE5_1"
MAIN_DEPOT_ID = "2394011"

SOURCE_STEMS = (
    "Pal/Content/Pal/DataTable/Character/DT_PalMonsterParameter",
    "Pal/Content/Pal/DataTable/Character/DT_PalMonsterParameter_Common",
    "Pal/Content/Pal/DataTable/PassiveSkill/DT_PassiveSkill_Main",
    "Pal/Content/Pal/DataTable/PassiveSkill/DT_PassiveSkill_Main_Common",
    "Pal/Content/Pal/DataTable/Text/DT_PalNameText_Common",
    "Pal/Content/Pal/DataTable/Text/DT_SkillNameText_Common",
    "Pal/Content/Pal/DataTable/Text/DT_SkillDescText_Common",
    "Pal/Content/Pal/DataTable/Waza/DT_WazaDataTable",
    "Pal/Content/Pal/DataTable/Waza/DT_WazaDataTable_Common",
    "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterLevel",
    "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterLevel_Common",
    "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterTamago",
    "Pal/Content/Pal/DataTable/Exp/DT_PalExpTable",
    "Pal/Content/Pal/DataTable/Friendship/DT_FriendshipRankTable",
)

CONVERTED_TABLE_STEMS = tuple(
    stem for stem in SOURCE_STEMS if "/Text/" not in stem
)


@dataclass
class AuditResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    source_files_sha256: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def require(self, condition: bool, message: str) -> None:
        if not condition:
            self.errors.append(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": self.errors,
            "warnings": self.warnings,
            "metrics": self.metrics,
            "source_files_sha256": self.source_files_sha256,
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalise_value(value: Any) -> Any:
    """Normalise UAssetAPI's textual zero while preserving all other data."""

    if isinstance(value, str) and value in {"+0", "-0"}:
        return 0.0
    if isinstance(value, list):
        return [_normalise_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalise_value(item) for key, item in value.items()}
    return value


def load_uasset_datatable(path: Path) -> list[tuple[str, dict[str, Any]]]:
    """Read UAssetGUI/UAssetAPI JSON and return ordered DataTable rows."""

    document = _json(path)
    exports = document.get("Exports") if isinstance(document, dict) else None
    if not isinstance(exports, list):
        raise ValueError(f"UAssetAPI JSONにExportsがありません: {path}")

    table_rows: list[Any] | None = None
    for export in exports:
        if not isinstance(export, dict):
            continue
        table = export.get("Table")
        if isinstance(table, dict) and isinstance(table.get("Data"), list):
            table_rows = table["Data"]
            break
    if table_rows is None:
        raise ValueError(f"UAssetAPI JSONにDataTableがありません: {path}")

    rows: list[tuple[str, dict[str, Any]]] = []
    for raw_row in table_rows:
        if not isinstance(raw_row, dict) or not isinstance(raw_row.get("Name"), str):
            raise ValueError(f"DataTable行のNameが不正です: {path}")
        properties = raw_row.get("Value")
        if not isinstance(properties, list):
            raise ValueError(f"DataTable行のValueが不正です: {path}")
        row: dict[str, Any] = {}
        for prop in properties:
            if not isinstance(prop, dict) or not isinstance(prop.get("Name"), str):
                continue
            row[prop["Name"]] = _normalise_value(prop.get("Value"))
        rows.append((raw_row["Name"], row))
    return rows


def build_learnset(
    level_rows: Iterable[tuple[str, Mapping[str, Any]]],
    egg_rows: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Build the editor learnset while reproducing the game's stray-space fix."""

    result: dict[str, list[dict[str, Any]]] = {}
    for rows, source in ((level_rows, "levelup"), (egg_rows, "egg")):
        for _row_name, row in rows:
            pal_id = re.sub(r"\s+", "", str(row.get("PalID", "")))
            waza_id = row.get("WazaID")
            if not pal_id or not isinstance(waza_id, str) or not waza_id:
                continue
            entry: dict[str, Any] = {"WazaID": waza_id, "source": source}
            if source == "levelup":
                entry["level"] = int(row.get("Level", 0))
            result.setdefault(pal_id, []).append(entry)
    return result


def build_exp_table(
    rows: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, dict[str, Any]]:
    return {name: dict(values) for name, values in rows}


def build_friendship_table(
    rows: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for name, values in rows:
        # UAssetAPI retains the source typo, while the established FModel
        # export normalised it.  Keep the public catalog key stable.
        result[name] = {
            ("FriendshipRank" if key == "FriendShipRank" else key): value
            for key, value in values.items()
        }
    return result


def _strip_enum(value: Any, prefix: str) -> Any:
    if isinstance(value, str) and value.startswith(prefix):
        return value[len(prefix) :]
    return value


def build_active_skills(
    rows: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for _row_name, row in rows:
        if row.get("DisabledData") is True:
            continue
        raw_id = row.get("WazaType")
        if not isinstance(raw_id, str) or not raw_id:
            continue
        asset = str(_strip_enum(raw_id, "EPalWazaID::"))
        result[asset] = {
            "asset": asset,
            "element": _strip_enum(row.get("Element", ""), "EPalElementType::"),
            "power": row.get("Power", 0),
            "display_power": row.get("DisplayPower", 0),
            "cooldown": row.get("CoolTime", 0),
            # The existing catalog deliberately stores WazaType here.  This is
            # retained for compatibility with the editor's filters.
            "category": asset,
            "min_range": row.get("MinRange", 0),
            "max_range": row.get("MaxRange", 0),
            "max_height_diff": row.get("MaxHeightDiff", 0),
            "effect_type_1": _strip_enum(
                row.get("EffectType1", ""), "EPalAdditionalEffectType::"
            ),
            "effect_value_1": row.get("EffectValue1", 0),
            "effect_type_2": _strip_enum(
                row.get("EffectType2", ""), "EPalAdditionalEffectType::"
            ),
            "effect_value_2": row.get("EffectValue2", 0),
            "force_ragdoll_size": row.get("ForceRagdollSize", ""),
            "strength": row.get("Strength", ""),
            "is_weapon_damage": bool(row.get("bIsWeaponDamage", False)),
            "is_explosion_damage": bool(row.get("bIsExplosionDamage", False)),
            "camera_shake": row.get("CameraShake", ""),
        }
    return result


def values_equal(left: Any, right: Any) -> bool:
    if (
        isinstance(left, (int, float))
        and not isinstance(left, bool)
        and isinstance(right, (int, float))
        and not isinstance(right, bool)
    ):
        return math.isclose(float(left), float(right), rel_tol=1e-7, abs_tol=1e-6)
    return left == right


def _table_path(extracted_root: Path, stem: str) -> Path:
    return extracted_root / f"{stem}.uasset.json"


def _check_matching_common_table(
    result: AuditResult,
    extracted_root: Path,
    main_stem: str,
    common_stem: str,
    metric: str,
) -> list[tuple[str, dict[str, Any]]]:
    main = load_uasset_datatable(_table_path(extracted_root, main_stem))
    common = load_uasset_datatable(_table_path(extracted_root, common_stem))
    result.require(main == common, f"{metric}のMain/Common DataTableが一致しません")
    result.metrics[metric] = len(main)
    return main


CHARACTER_FIELD_MAP: dict[str, tuple[str | None, str]] = {
    "HP": ("stats", "hp"),
    "MeleeAttack": ("stats", "melee_attack"),
    "ShotAttack": ("stats", "shot_attack"),
    "Defense": ("stats", "defense"),
    "Support": ("stats", "support"),
    "CraftSpeed": ("stats", "craft_speed"),
    "MaxFullStomach": ("stats", "max_full_stomach"),
    "FoodAmount": ("stats", "food_amount"),
    "ZukanIndex": ("stats", "zukan_index"),
    "Rarity": ("stats", "rarity"),
    "RunSpeed": ("stats", "run_speed"),
    "RideSprintSpeed": ("stats", "ride_sprint_speed"),
    "Friendship_HP": (None, "friendship_hp"),
    "Friendship_ShotAttack": (None, "friendship_shotattack"),
    "Friendship_Defense": (None, "friendship_defense"),
}


def _audit_characters(
    result: AuditResult,
    rows: Sequence[tuple[str, Mapping[str, Any]]],
    characters: Mapping[str, Any],
    resources_root: Path,
) -> None:
    pals = characters.get("pals")
    npcs = characters.get("npcs")
    if not isinstance(pals, list) or not isinstance(npcs, list):
        result.errors.append("characters.jsonのpals/npcsが不正です")
        return
    catalog = {
        item.get("asset", "").casefold(): item
        for item in pals
        if isinstance(item, dict) and isinstance(item.get("asset"), str)
    }
    missing = [row_id for row_id, _row in rows if row_id.casefold() not in catalog]
    result.require(not missing, f"PAKのCharacterIDがカタログにありません: {missing[:10]}")

    mismatches: list[str] = []
    for row_id, row in rows:
        target = catalog.get(row_id.casefold())
        if not isinstance(target, dict):
            continue
        for source_key, (group, target_key) in CHARACTER_FIELD_MAP.items():
            if source_key not in row:
                continue
            target_group = target.get(group) if group else target
            actual = target_group.get(target_key) if isinstance(target_group, dict) else None
            if not values_equal(row[source_key], actual):
                mismatches.append(
                    f"{row_id}.{source_key}: PAK={row[source_key]!r}, catalog={actual!r}"
                )
        for work_name in (
            "EmitFlame",
            "Watering",
            "Seeding",
            "GenerateElectricity",
            "Handcraft",
            "Collection",
            "Deforest",
            "Mining",
            "OilExtraction",
            "ProductMedicine",
            "Cool",
            "Transport",
            "MonsterFarm",
        ):
            source_key = f"WorkSuitability_{work_name}"
            work = target.get("work_suitabilities")
            if source_key in row and (
                not isinstance(work, dict)
                or not values_equal(row[source_key], work.get(work_name))
            ):
                mismatches.append(f"{row_id}.{source_key}")
    result.require(
        not mismatches,
        "キャラクター編集値がPAKと一致しません: " + "; ".join(mismatches[:10]),
    )

    public_roster = [
        item
        for item in pals
        if isinstance(item, dict)
        and isinstance(item.get("stats"), dict)
        and isinstance(item["stats"].get("zukan_index"), (int, float))
        and not isinstance(item["stats"].get("zukan_index"), bool)
        and item["stats"]["zukan_index"] > 0
    ]
    missing_roster_icons: list[str] = []
    internal_missing_icons: list[str] = []
    for item in [*pals, *npcs]:
        if not isinstance(item, dict) or not isinstance(item.get("icon"), str):
            continue
        icon = resources_root / item["icon"].lstrip("/")
        if icon.is_file():
            continue
        stats = item.get("stats")
        if (
            isinstance(stats, dict)
            and isinstance(stats.get("zukan_index"), (int, float))
            and stats["zukan_index"] > 0
        ):
            missing_roster_icons.append(str(item.get("asset", "")))
        else:
            internal_missing_icons.append(str(item.get("asset", "")))
    result.require(
        not missing_roster_icons,
        f"図鑑掲載パルのアイコンがありません: {missing_roster_icons[:10]}",
    )
    if internal_missing_icons:
        result.warnings.append(
            "PAKに専用アイコンがない図鑑外・内部CharacterID: "
            f"{len(internal_missing_icons)}件"
        )
    result.metrics.update(
        {
            "catalog_pals": len(pals),
            "catalog_npcs": len(npcs),
            "public_roster": len(public_roster),
            "public_roster_icons_missing": len(missing_roster_icons),
            "internal_icons_missing": len(internal_missing_icons),
        }
    )


def _audit_passives(
    result: AuditResult,
    rows: Sequence[tuple[str, Mapping[str, Any]]],
    skills: Mapping[str, Any],
) -> None:
    passives = skills.get("passives")
    if not isinstance(passives, list):
        result.errors.append("skills.jsonのpassivesが不正です")
        return
    source_ids = {row_id.casefold() for row_id, _row in rows}
    catalog_ids = {
        item.get("asset", "").casefold()
        for item in passives
        if isinstance(item, dict) and isinstance(item.get("asset"), str)
    }
    missing = sorted(source_ids - catalog_ids)
    extra = sorted(catalog_ids - source_ids)
    result.require(not missing, f"PAKのパッシブIDがカタログにありません: {missing[:10]}")
    result.require(not extra, f"PAKにないパッシブIDがカタログにあります: {extra[:10]}")
    result.metrics["passive_skills"] = len(source_ids)


def _audit_active_skills(
    result: AuditResult,
    source: Mapping[str, Mapping[str, Any]],
    skills: Mapping[str, Any],
) -> None:
    active = skills.get("skills")
    if not isinstance(active, list):
        result.errors.append("skills.jsonのskillsが不正です")
        return
    catalog = {
        item.get("asset", "").casefold(): item
        for item in active
        if isinstance(item, dict) and isinstance(item.get("asset"), str)
    }
    source_ci = {asset.casefold(): values for asset, values in source.items()}
    result.require(
        source_ci.keys() == catalog.keys(),
        "有効なアクティブスキルID集合がPAKと一致しません",
    )
    mismatches: list[str] = []
    for asset, expected in source_ci.items():
        actual = catalog.get(asset)
        if not isinstance(actual, dict):
            continue
        for key, value in expected.items():
            if not values_equal(value, actual.get(key)):
                mismatches.append(
                    f"{expected['asset']}.{key}: PAK={value!r}, catalog={actual.get(key)!r}"
                )
    result.require(
        not mismatches,
        "アクティブスキル編集値がPAKと一致しません: "
        + "; ".join(mismatches[:10]),
    )
    result.metrics["active_skills"] = len(source_ci)


def _expected_source_hashes(resources_root: Path) -> dict[str, str]:
    expected: dict[str, str] = {}
    ja = _json(resources_root / "ja-JP.json")
    manifest = _json(resources_root / "catalog_manifest.json")
    for document in (ja, manifest):
        source = document.get("source") if isinstance(document, dict) else None
        hashes = source.get("source_files_sha256") if isinstance(source, dict) else None
        if isinstance(hashes, dict):
            expected.update(
                {
                    str(path): str(digest).lower()
                    for path, digest in hashes.items()
                    if isinstance(path, str) and isinstance(digest, str)
                }
            )
    return expected


def audit_catalog(extracted_root: Path, resources_root: Path) -> AuditResult:
    result = AuditResult()
    expected_hashes = _expected_source_hashes(resources_root)
    for stem in SOURCE_STEMS:
        for extension in ("uasset", "uexp"):
            rel = f"{stem}.{extension}"
            path = extracted_root / rel
            if not path.is_file():
                result.errors.append(f"抽出済みソースがありません: {rel}")
                continue
            digest = sha256_file(path)
            result.source_files_sha256[rel] = digest
            expected = expected_hashes.get(rel)
            if expected is not None:
                result.require(digest == expected, f"ソースSHA-256不一致: {rel}")

    try:
        character_rows = _check_matching_common_table(
            result,
            extracted_root,
            SOURCE_STEMS[0],
            SOURCE_STEMS[1],
            "character_rows",
        )
        passive_rows = _check_matching_common_table(
            result,
            extracted_root,
            SOURCE_STEMS[2],
            SOURCE_STEMS[3],
            "passive_rows",
        )
        waza_rows = _check_matching_common_table(
            result,
            extracted_root,
            "Pal/Content/Pal/DataTable/Waza/DT_WazaDataTable",
            "Pal/Content/Pal/DataTable/Waza/DT_WazaDataTable_Common",
            "raw_waza_rows",
        )
        level_rows = _check_matching_common_table(
            result,
            extracted_root,
            "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterLevel",
            "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterLevel_Common",
            "level_learnset_rows",
        )
        egg_rows = load_uasset_datatable(
            _table_path(
                extracted_root,
                "Pal/Content/Pal/DataTable/Waza/DT_WazaMasterTamago",
            )
        )
        exp_rows = load_uasset_datatable(
            _table_path(
                extracted_root, "Pal/Content/Pal/DataTable/Exp/DT_PalExpTable"
            )
        )
        friendship_rows = load_uasset_datatable(
            _table_path(
                extracted_root,
                "Pal/Content/Pal/DataTable/Friendship/DT_FriendshipRankTable",
            )
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result.errors.append(str(exc))
        return result

    characters = _json(resources_root / "characters.json")
    skills = _json(resources_root / "skills.json")
    _audit_characters(result, character_rows, characters, resources_root)
    _audit_passives(result, passive_rows, skills)
    active = build_active_skills(waza_rows)
    _audit_active_skills(result, active, skills)

    learnset = build_learnset(level_rows, egg_rows)
    expected_learnset = _json(resources_root / "pals_learnset.json").get("learnset")
    result.require(
        learnset == expected_learnset,
        "pals_learnset.jsonがPAKのLevel/Egg DataTableと一致しません",
    )
    result.metrics["egg_learnset_rows"] = len(egg_rows)
    result.metrics["learnset_characters"] = len(learnset)
    result.metrics["learnset_entries"] = sum(len(items) for items in learnset.values())

    exp = build_exp_table(exp_rows)
    result.require(
        exp == _json(resources_root / "pal_exp_table.json"),
        "pal_exp_table.jsonがPAKのEXP DataTableと一致しません",
    )
    result.metrics["exp_rows"] = len(exp)

    friendship = build_friendship_table(friendship_rows)
    result.require(
        friendship == _json(resources_root / "friendship.json"),
        "friendship.jsonがPAKのDataTableと一致しません",
    )
    result.metrics["friendship_rows"] = len(friendship)
    return result


def extract_sources(pak: Path, repak: Path, output: Path) -> None:
    command = [str(repak), "unpack", "--quiet", "--force", "-o", str(output)]
    for stem in SOURCE_STEMS:
        for extension in ("uasset", "uexp"):
            command.extend(("--include", f"{stem}.{extension}"))
    command.append(str(pak))
    subprocess.run(command, check=True)


def convert_tables(extracted_root: Path, uassetgui: Path) -> None:
    for stem in CONVERTED_TABLE_STEMS:
        source = extracted_root / f"{stem}.uasset"
        destination = extracted_root / f"{stem}.uasset.json"
        if destination.is_file():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                str(uassetgui),
                "tojson",
                str(source),
                str(destination),
                ENGINE_VERSION,
            ],
            check=True,
        )
        if not destination.is_file():
            raise RuntimeError(f"UAssetGUIがJSONを生成しませんでした: {source}")


def read_appmanifest(path: Path) -> tuple[str | None, str | None]:
    text = path.read_text(encoding="utf-8", errors="replace")
    build = re.search(r'"buildid"\s+"(\d+)"', text, flags=re.IGNORECASE)
    depot_block = re.search(
        rf'"{re.escape(MAIN_DEPOT_ID)}"\s*\{{(?P<body>.*?)\}}',
        text,
        flags=re.DOTALL,
    )
    manifest = (
        re.search(r'"manifest"\s+"(\d+)"', depot_block.group("body"))
        if depot_block
        else None
    )
    return (
        build.group(1) if build else None,
        manifest.group(1) if manifest else None,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="最新版Palworld Dedicated Server PAKとゲームデータを厳密監査します。"
    )
    default_resources = Path(__file__).resolve().parents[2] / "resources" / "game_data"
    parser.add_argument("--pak", type=Path, help="Pal-WindowsServer.pak")
    parser.add_argument("--repak", type=Path, help="repak.exe")
    parser.add_argument("--uassetgui", type=Path, help="UAssetGUI.exe")
    parser.add_argument(
        "--extracted-root",
        type=Path,
        help="既に選択抽出・変換したルート（再監査用）",
    )
    parser.add_argument("--resources", type=Path, default=default_resources)
    parser.add_argument("--appmanifest", type=Path)
    parser.add_argument("--build-id")
    parser.add_argument("--depot-manifest-id")
    parser.add_argument("--expected-pak-sha256")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.extracted_root is None and (
        args.pak is None or args.repak is None or args.uassetgui is None
    ):
        print(
            "エラー: --extracted-root、または --pak/--repak/--uassetgui が必要です。",
            file=sys.stderr,
        )
        return 2

    temporary: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.extracted_root is not None:
            extracted_root = args.extracted_root.resolve()
            if args.uassetgui is not None:
                convert_tables(extracted_root, args.uassetgui.resolve())
        else:
            temporary = tempfile.TemporaryDirectory(prefix="palworld-pak-audit-")
            extracted_root = Path(temporary.name)
            extract_sources(args.pak.resolve(), args.repak.resolve(), extracted_root)
            convert_tables(extracted_root, args.uassetgui.resolve())

        result = audit_catalog(extracted_root, args.resources.resolve())
        if args.pak is not None:
            pak_digest = sha256_file(args.pak.resolve())
            result.metrics["pak_sha256"] = pak_digest
            if args.expected_pak_sha256:
                result.require(
                    pak_digest == args.expected_pak_sha256.lower(),
                    "PAKのSHA-256が指定値と一致しません",
                )
        if args.appmanifest is not None:
            build, manifest = read_appmanifest(args.appmanifest.resolve())
            result.metrics["dedicated_server_build_id"] = build
            result.metrics["main_depot_manifest_id"] = manifest
            if args.build_id:
                result.require(build == args.build_id, "appmanifestのbuildidが不一致です")
            if args.depot_manifest_id:
                result.require(
                    manifest == args.depot_manifest_id,
                    "appmanifestのメインdepot manifestが不一致です",
                )
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        return 0 if result.ok else 1
    except (OSError, subprocess.CalledProcessError, RuntimeError, ValueError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
