from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


catalog_module = import_from("uid_pal_editor.catalog")


ROOT = Path(__file__).resolve().parents[3]
GAME_DATA = ROOT / "resources" / "game_data"


def test_bundled_palworld_1_0_catalog_has_latest_ids_and_metadata() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)

    assert catalog.catalog_id == "palworld-1.0-steam-build-24181105"
    assert catalog.palworld_version == "1.0"
    assert catalog.expected_server_build_id == "24181105"
    assert len(catalog.pal_exp_totals) == 80
    assert catalog.max_pal_exp == 144_829_235
    assert len(catalog.safe_universal_active_skill_ids) == 105
    assert "FireBall" in catalog.safe_universal_active_skill_ids
    assert "Unique_WorldTreeDragon_Supernova" not in (
        catalog.safe_universal_active_skill_ids
    )
    assert catalog.counts == {
        "characters": 1123,
        "pal_characters": 753,
        "selectable_characters": 289,
        "passives": 1905,
        "selectable_passives": 115,
        "displayable_passives": 115,
        "active_skills": 375,
        "world_tree_passives": 7,
        "mutation_passives": 5,
        "elements": 9,
        "learnset_characters": 723,
    }
    assert catalog.is_known_character("WorldTreeDragon")
    assert catalog.official_roster_count == 287
    assert catalog.selectable_character_count == 289
    assert catalog.is_selectable_character("PlantSlime_Flower")
    assert catalog.is_selectable_character("plantslime_flower")
    assert not catalog.is_selectable_character("Baphomet_Dark_Oilrig")
    assert not catalog.is_selectable_character("GrassPanda_Electric_Tower")
    assert not catalog.is_selectable_character("Quest_Farmer03_PinkCat")
    assert not catalog.is_selectable_character("SUMMON_DarkAlien")
    assert catalog.character_name("WorldTreeDragon") == "ゼロヴァース"
    assert catalog.character_data("WorldTreeDragon")["name"] == "Astralym"
    assert catalog.character_data("WorldTreeDragon")["name_ja_JP"] == "ゼロヴァース"
    assert catalog.character_data("WorldTreeDragon")["localized_names"] == {
        "ja-JP": "ゼロヴァース"
    }
    assert catalog.character_data("WorldTreeDragon")["partner_skill"]
    assert catalog.is_known_active("EPalWazaID::Unique_WorldTreeDragon_Supernova")
    assert catalog.active_data("Unique_WorldTreeDragon_Supernova")["power"] == 1000
    assert catalog.is_in_learnset(
        "GYM_WorldTreeDragon", "EPalWazaID::Unique_WorldTreeDragon_PaldiumCannon"
    )
    assert catalog.is_world_tree_passive("WorldTree_MoveSpeed")
    assert catalog.passive_name("WorldTree_MoveSpeed") == "次元跳躍"
    assert catalog.is_mutation_passive("MutationPal_Immortal")
    assert catalog.passive_name("MutationPal_Immortal") == "不死身"
    assert catalog.passive_data("MutationPal_Immortal")["add_mutation_pal"] is True
    assert catalog.passive_data("MutationPal_Immortal")["name"] == "Immortality"
    assert catalog.passive_data("Legend")["description_ja_JP"].startswith("攻撃+")
    assert catalog.passive_skill_class("PAL_ALLAttack_up2") == "normal"
    assert catalog.passive_skill_class("Legend") == "limited"
    assert catalog.passive_skill_class("Rare") == "rare"
    assert catalog.passive_skill_class("WorldTree_MoveSpeed") == "world_tree"
    assert catalog.passive_skill_class("MutationPal_Immortal") == "mutation"
    assert catalog.passive_skill_class("ATK_up_PartnerSkill_1") == "internal"
    assert len(catalog.passive_skill_ids_for_character("Anubis")) == 115
    # The WPF hides human/internal CharacterIDs, and the backend contract must
    # enforce the same boundary when JSON import bypasses the UI.
    assert not catalog.is_pal_character("Male_DarkTrader01")
    assert catalog.active_skill_ids_for_character("Male_DarkTrader01") == frozenset()
    assert catalog.passive_skill_ids_for_character("Male_DarkTrader01") == frozenset()
    assert catalog.active_name("AirCanon") == "エアーキャノン"
    assert catalog.active_data("AirCanon")["name"] == "Air Cannon"
    assert catalog.active_data("AirCanon")["description_ja_JP"] == (
        "高速で飛ぶ空気の塊を発射する。"
    )
    for passive_id in (
        "RideJumpCount_Increase1",
        "ReloadSpeedUp_Passive",
        "WorkSuitabilityAddRank_MonsterFarm_2",
        "Deffence_up2_2",
    ):
        assert catalog.is_known_passive(passive_id)
    assert catalog.passive_work_suitability_bonus(
        [
            "WorkSuitabilityAddRank_MonsterFarm_2",
            "WorkSuitabilityAddRank_MonsterFarm_2",
        ]
    ) == {"MonsterFarm": 2}
    assert catalog.passive_work_suitability_bonus(
        ["WorkSuitabilityAddRank_MonsterFarm_ToBaseCampPal"]
    ) == {}


def test_official_japanese_overlay_has_verified_display_coverage_and_fallbacks() -> None:
    localized = json.loads((GAME_DATA / "ja-JP.json").read_text(encoding="utf-8"))
    characters = json.loads(
        (GAME_DATA / "characters.json").read_text(encoding="utf-8")
    )
    skills = json.loads((GAME_DATA / "skills.json").read_text(encoding="utf-8"))
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)

    assert localized["locale"] == "ja-JP"
    assert localized["dedicated_server_build_id"] == "24181105"
    assert localized["fallback_order"] == ["ja-JP", "en", "asset_id"]
    assert localized["coverage"] == {
        "characters": {
            "catalog_total": 1123,
            "localized_names": 726,
            "roster_entries": 303,
            "localized_roster_entries": 303,
            "roster_localization_keys": 288,
        },
        "passives": {
            "catalog_total": 1905,
            "localized_names": 488,
            "localized_descriptions": 118,
            "displayable_total": 115,
            "localized_displayable_names": 115,
            "localized_displayable_descriptions": 94,
        },
        "active_skills": {
            "catalog_total": 375,
            "localized_names": 328,
            "localized_descriptions": 323,
            "unlocalized_names": 47,
            "unlocalized_normal_pal_learnset": 0,
            "unlocalized_boss_only_learnset": 25,
            "unlocalized_not_in_learnset": 22,
        },
    }

    roster = [
        item
        for item in characters["pals"]
        if isinstance(item.get("stats"), dict)
        and isinstance(item["stats"].get("zukan_index"), (int, float))
        and not isinstance(item["stats"]["zukan_index"], bool)
        and item["stats"]["zukan_index"] > 0
    ]
    assert len(roster) == 303
    assert all(
        catalog.character_data(item["asset"]).get("name_ja_JP") for item in roster
    )

    displayable = [
        item
        for item in skills["passives"]
        if item.get("category") == "EPalPassiveCategory::SortDisplayable"
    ]
    assert len(displayable) == 115
    assert all(
        catalog.passive_data(item["asset"]).get("name_ja_JP")
        for item in displayable
    )

    # This internal 1.0 ID has no official Japanese DataTable key.  The
    # original English/asset label is deliberately retained instead of being
    # guessed or machine-translated.
    internal_skill = "Unique_WorldTreeDragon_Supernova"
    assert catalog.active_name(internal_skill) == internal_skill
    assert "name_ja_JP" not in catalog.active_data(internal_skill)


def test_character_technique_candidates_are_species_scoped_and_fail_closed() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)

    anubis = catalog.active_skill_ids_for_character("Anubis")
    anubis_species = catalog.active_skill_ids_for_character(
        "anubis", include_universal=False
    )

    assert len(anubis_species) == 9
    assert "FireBall" in anubis  # manifest-audited universal technique
    assert "Unique_Anubis_GroundPunch" in anubis
    assert "Unique_SheepBall_Roll" not in anubis
    assert "Unique_WorldTreeDragon_Supernova" not in anubis
    assert catalog.mastered_skill_ids_for_character("Anubis") == anubis
    assert catalog.active_skill_ids_for_character("NotInCatalog") == frozenset()

    details = catalog.active_skill_details_for_character("Anubis")
    assert details["Unique_Anubis_GroundPunch"] == {
        "sources": ["levelup"],
        "learn_levels": [40],
        "first_learn_level": 40,
        "source": "levelup",
        "level": 40,
        "universal": False,
        "universally_usable": False,
    }
    assert details["FireBall"]["source"] == "universal"
    assert details["FireBall"]["level"] is None
    assert details["FireBall"]["universally_usable"] is True

    # Unreal FName matching is case-insensitive.  The installed build contains
    # Boss_Anubis level-up rows and BOSS_Anubis egg rows, so both sources must
    # survive canonicalization instead of one silently overwriting the other.
    boss_details = catalog.active_skill_details_for_character("BOSS_Anubis")
    assert catalog.is_pal_character("BOSS_Anubis")
    assert boss_details["PowerBall"]["sources"] == ["levelup", "universal"]
    assert boss_details["PowerBall"]["level"] == 7
    assert boss_details["BlizzardLance"]["sources"] == ["egg", "universal"]
    assert boss_details["BlizzardLance"]["source"] == "egg"

    for character_id in catalog.selectable_character_ids:
        candidates = catalog.active_skill_ids_for_character(character_id)
        assert candidates <= catalog.active_skill_ids
        for skill_id in candidates - catalog.safe_universal_active_skill_ids:
            assert catalog.is_in_learnset(character_id, skill_id)


def test_passive_assignment_source_classification_is_complete() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)
    counts: dict[str, int] = {}
    for passive_id in catalog.passive_skill_ids:
        classification = catalog.passive_skill_class(passive_id)
        counts[classification] = counts.get(classification, 0) + 1

    assert counts == {
        "normal": 85,
        "limited": 17,
        "rare": 1,
        "world_tree": 7,
        "mutation": 5,
        "internal": 1790,
    }
    assert catalog.selectable_passive_skill_ids == catalog.displayable_passive_ids


def test_selectable_character_contract_keeps_only_player_forms() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)
    manifest = json.loads(
        (GAME_DATA / "catalog_manifest.json").read_text(encoding="utf-8")
    )

    excluded = set(manifest[catalog_module.NON_PLAYER_ROSTER_FIELD])
    assert len(excluded) == 14
    assert not (excluded & catalog.selectable_character_ids)
    assert len(catalog.selectable_character_ids) == 289
    # Capturable special Gumoss remains distinct from its normal form.
    assert {"PlantSlime", "PlantSlime_Flower"} <= catalog.selectable_character_ids


def test_bundled_catalog_manifest_hashes_and_counts_are_valid() -> None:
    audit = catalog_module.audit_game_data_catalog(GAME_DATA, search_start=ROOT)

    assert audit.ok, audit.errors
    assert audit.expected_server_build_id == "24181105"
    assert audit.actual_counts["characters.json:pals"] == 1123
    assert audit.actual_counts["characters.json:npcs"] == 33
    assert audit.actual_counts["skills.json:passives"] == 1905
    assert audit.actual_counts["skills.json:skills"] == 375
    assert audit.actual_counts["ja-JP.json:characters"] == 726
    assert audit.actual_counts["ja-JP.json:passives"] == 489
    assert audit.actual_counts["ja-JP.json:active_skills"] == 328


def _copy_bundled_audit_catalog(destination: Path) -> dict:
    manifest = json.loads(
        (GAME_DATA / "catalog_manifest.json").read_text(encoding="utf-8")
    )
    for filename in ("catalog_manifest.json", *manifest["files"]):
        shutil.copy2(GAME_DATA / filename, destination / filename)
    return manifest


@pytest.mark.parametrize(
    ("allowlist", "expected_message"),
    [
        (["FireBall", "EPalWazaID::fireball"], "重複ID"),
        (["FutureHarmlessLookingTechnique"], "skills.jsonに存在しないID"),
        ([], "空でないJSON配列"),
    ],
)
def test_catalog_audit_rejects_invalid_safe_universal_skill_contract(
    tmp_path: Path,
    monkeypatch,
    allowlist,
    expected_message: str,
) -> None:
    manifest = _copy_bundled_audit_catalog(tmp_path)
    manifest[catalog_module.SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD] = allowlist
    (tmp_path / "catalog_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    monkeypatch.setattr(
        catalog_module,
        "detect_steam_server_build",
        lambda _start: (manifest["dedicated_server_build_id"], None),
    )

    audit = catalog_module.audit_game_data_catalog(tmp_path)

    assert not audit.ok
    assert any(expected_message in message for message in audit.errors)


def test_catalog_accessor_fails_closed_for_unknown_safe_universal_skill() -> None:
    catalog = catalog_module.GameDataCatalog(
        character_ids=frozenset({"TestPal"}),
        passive_skill_ids=frozenset({"TestPassive"}),
        active_skill_ids=frozenset({"FireBall", "FutureHarmlessLookingTechnique"}),
        manifest={
            catalog_module.SAFE_UNIVERSAL_ACTIVE_SKILLS_FIELD: [
                "FireBall",
                "NotInActiveCatalog",
            ]
        },
    )

    assert catalog.safe_universal_active_skill_ids == frozenset()


def test_work_suitability_effect_pairs_support_later_slots_and_base_zero() -> None:
    catalog = catalog_module.GameDataCatalog(
        character_ids=frozenset({"ZeroWorker"}),
        passive_skill_ids=frozenset({"SecondEffect"}),
        active_skill_ids=frozenset({"NoneSkill"}),
        character_metadata={
            "ZeroWorker": {"work_suitabilities": {"MonsterFarm": 0}}
        },
        passive_skill_metadata={
            "SecondEffect": {
                "efftype1": "EPalPassiveSkillEffectType::no",
                "effect1": 99.0,
                "target_type1": "EPalPassiveSkillEffectTargetType::ToSelf",
                "efftype2": (
                    "EPalPassiveSkillEffectType::"
                    "WorkSuitabilityAddRank_MonsterFarm"
                ),
                "effect2": 1.0,
                "target_type2": "EPalPassiveSkillEffectTargetType::ToSelf",
            }
        },
    )

    assert catalog.passive_work_suitability_bonus(["SecondEffect"]) == {
        "MonsterFarm": 1
    }
    effective = catalog.effective_work_suitability(
        "ZeroWorker", ["SecondEffect"], {}
    )
    assert tuple(effective) == catalog_module.WORK_SUITABILITY_ORDER
    assert len(effective) == 13
    assert effective["MonsterFarm"] == 1
    assert all(
        rank == 0
        for work_type, rank in effective.items()
        if work_type != "MonsterFarm"
    )


def test_catalog_audit_fails_closed_when_build_cannot_be_detected(monkeypatch) -> None:
    monkeypatch.setattr(
        catalog_module, "detect_steam_server_build", lambda _start: (None, None)
    )

    audit = catalog_module.audit_game_data_catalog(GAME_DATA, search_start=ROOT)

    assert not audit.ok
    assert any("検出できません" in message for message in audit.errors)


def test_catalog_audit_rejects_incomplete_manifest(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "catalog_manifest.json").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        catalog_module,
        "detect_steam_server_build",
        lambda _start: ("24088465", None),
    )

    audit = catalog_module.audit_game_data_catalog(tmp_path)

    assert not audit.ok
    assert any("schema_version" in message for message in audit.errors)
    assert any("friendship.json" in message for message in audit.errors)
    assert any("dedicated_server_build_id" in message for message in audit.errors)


def test_explicit_build_search_never_falls_back_to_unrelated_install(tmp_path: Path) -> None:
    build_id, manifest_path = catalog_module.detect_steam_server_build(tmp_path)

    assert build_id is None
    assert manifest_path is None


def _write_minimal_versioned_catalog(
    directory: Path, exp_rows: dict[str, object] | None
) -> None:
    (directory / "characters.json").write_text(
        json.dumps({"pals": [{"asset": "TestPal"}], "npcs": []}),
        encoding="utf-8",
    )
    (directory / "skills.json").write_text(
        json.dumps(
            {
                "passives": [{"asset": "TestPassive"}],
                "skills": [{"asset": "TestActive"}],
            }
        ),
        encoding="utf-8",
    )
    (directory / "catalog_manifest.json").write_text(
        json.dumps({"max_level": 3}), encoding="utf-8"
    )
    if exp_rows is not None:
        (directory / "pal_exp_table.json").write_text(
            json.dumps(exp_rows), encoding="utf-8"
        )


def test_catalog_read_errors_do_not_expose_english_json_or_os_messages(
    tmp_path: Path,
) -> None:
    (tmp_path / "characters.json").write_text("{broken", encoding="utf-8")

    with pytest.raises(ValueError) as invalid_json:
        catalog_module.load_game_data_catalog(tmp_path)
    assert "ゲームデータカタログのJSON形式が不正です" in str(invalid_json.value)
    assert "Expecting" not in str(invalid_json.value)

    (tmp_path / "characters.json").unlink()
    with pytest.raises(ValueError) as missing_file:
        catalog_module.load_game_data_catalog(tmp_path)
    assert "ゲームデータカタログを読み込めません" in str(missing_file.value)
    assert "No such file" not in str(missing_file.value)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (None, "pal_exp_table.jsonがありません"),
        (
            {"1": {"PalTotalEXP": 0}, "2": {"PalTotalEXP": 10}},
            "レベル3の行がありません",
        ),
        (
            {
                "1": {"PalTotalEXP": 0},
                "2": {"PalTotalEXP": True},
                "3": {"PalTotalEXP": 20},
            },
            "レベル2のPalTotalEXPは0以上の整数",
        ),
        (
            {
                "1": {"PalTotalEXP": 0},
                "2": {"PalTotalEXP": 10},
                "3": {"PalTotalEXP": 10},
            },
            "PalTotalEXPはレベル3で増加する必要があります",
        ),
    ],
)
def test_versioned_catalog_rejects_missing_or_invalid_exp_table(
    tmp_path: Path, rows, message
) -> None:
    _write_minimal_versioned_catalog(tmp_path, rows)

    with pytest.raises(ValueError, match=message):
        catalog_module.load_game_data_catalog(tmp_path)


def test_versioned_catalog_loads_monotonic_exp_table(tmp_path: Path) -> None:
    _write_minimal_versioned_catalog(
        tmp_path,
        {
            "1": {"PalTotalEXP": 0},
            "2": {"PalTotalEXP": 10},
            "3": {"PalTotalEXP": 30},
        },
    )

    catalog = catalog_module.load_game_data_catalog(tmp_path)

    assert catalog.pal_exp_totals == {1: 0, 2: 10, 3: 30}
    assert catalog.max_pal_exp == 30


def test_catalog_audit_rejects_parent_path_file_entry(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "catalog_manifest.json").write_text(
        '{"files":{"../outside.json":{"sha256":"'
        + "0" * 64
        + '"}}}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        catalog_module,
        "detect_steam_server_build",
        lambda _start: ("24088465", None),
    )

    audit = catalog_module.audit_game_data_catalog(tmp_path)

    assert any("安全でないカタログマニフェスト" in message for message in audit.errors)
