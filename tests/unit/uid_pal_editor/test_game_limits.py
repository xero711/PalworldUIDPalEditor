from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


catalog_module = import_from("uid_pal_editor.catalog")
config_module = import_from("uid_pal_editor.config")
limits = import_from("uid_pal_editor.game_limits")

ROOT = Path(__file__).resolve().parents[3]
GAME_DATA = ROOT / "resources" / "game_data"


@pytest.fixture(scope="module")
def catalog():
    return catalog_module.load_game_data_catalog(GAME_DATA)


def test_bundled_catalog_exposes_verified_level_80_exp_limit(catalog) -> None:
    assert catalog.max_level == 80
    assert catalog.pal_total_exp(1) == 0
    assert catalog.pal_total_exp(78) == 131_035_519
    assert catalog.pal_total_exp(79) == 137_932_377
    assert catalog.max_pal_exp == 144_829_235
    assert limits.exp_bounds_for_level(78, catalog) == (
        131_035_519,
        137_932_376,
    )
    assert limits.exp_bounds_for_level(80, catalog) == (
        144_829_235,
        144_829_235,
    )
    assert limits.level_for_exp(137_932_376, catalog) == 78
    assert limits.level_for_exp(144_829_235, catalog) == 80


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ({}, "しきい値を利用できません"),
        ({1: 0, 3: 10}, "レベル2のパル経験値しきい値が無効"),
        ({1: 0, 2: True}, "レベル2のパル経験値しきい値が無効"),
        ({1: 0, 2: 0}, "レベル2で増加していません"),
    ],
)
def test_exp_helpers_fail_closed_for_missing_or_invalid_thresholds(
    source, message
) -> None:
    with pytest.raises(ValueError, match=message):
        limits.exp_bounds_for_level(1, source)


def test_max_level_exp_rejects_post_cap_accumulation(catalog) -> None:
    with pytest.raises(ValueError, match="経験値は0～144829235"):
        limits.level_for_exp(catalog.max_pal_exp + 1, catalog)


def test_derived_calculation_validation_messages_are_japanese(catalog) -> None:
    metadata = catalog.character_data("SheepBall")

    with pytest.raises(ValueError, match="レベルは整数で指定してください"):
        limits.calculate_pal_max_hp(metadata, level=True)
    with pytest.raises(ValueError, match="覚醒状態は真偽値で指定してください"):
        limits.calculate_pal_max_hp(metadata, level=1, awakening=1)
    with pytest.raises(ValueError, match="パッシブ効果率は-100より大きい"):
        limits.calculate_pal_max_hp(metadata, level=1, passive_percent=-100)
    with pytest.raises(ValueError, match="キャラクターメタデータ.*scaling/stats"):
        limits.calculate_pal_max_hp({}, level=1)


def test_effective_max_level_intersects_level_and_exp_configuration(catalog) -> None:
    assert limits.effective_max_level(
        catalog,
        configured_max_level=79,
        configured_max_exp=catalog.max_pal_exp,
    ) == 79
    assert limits.effective_max_level(
        catalog,
        configured_max_level=80,
        configured_max_exp=100,
    ) == 4
    assert catalog.pal_total_exp(4) <= 100 < catalog.pal_total_exp(5)


@pytest.mark.parametrize(
    ("points", "expected"),
    [
        (-9_223_372_036_854_775_808, -3),
        (-10_001, -3),
        (-10_000, -3),
        (-1_001, -3),
        (-1_000, -2),
        (-2, -2),
        (-1, -1),
        (0, 0),
        (5_999, 0),
        (6_000, 1),
        (199_999, 9),
        (200_000, 10),
        (250_000, 10),
    ],
)
def test_friendship_rank_matches_bundled_thresholds(points, expected) -> None:
    assert limits.friendship_rank(points) == expected


def test_self_passive_hp_uses_only_explicit_self_targets() -> None:
    metadata = {
        "Mixed": {
            "efftype1": "EPalPassiveSkillEffectType::MaxHP",
            "effect1": 10.0,
            "target_type1": "EPalPassiveSkillEffectTargetType::ToSelf",
            "efftype2": "EPalPassiveSkillEffectType::MaxHP",
            "effect2": 999.0,
            "target_type2": "EPalPassiveSkillEffectTargetType::ToTrainer",
            "efftype3": "EPalPassiveSkillEffectType::MaxHP",
            "effect3": 888.0,
            "target_type3": "EPalPassiveSkillEffectTargetType::ToBaseCampPal",
        }
    }

    assert limits.self_passive_max_hp_percent(["Mixed"], metadata) == 10.0
    assert limits.self_passive_max_hp_percent(["Missing"], metadata) is None


def test_max_hp_matches_audited_live_pal_formula(catalog) -> None:
    metadata = catalog.character_data("BOSS_KingWhale_otomo")

    # Audited live-save state: current HP was 18,673 after damage; the AIO
    # build-24088465 formula gives an undamaged maximum of 18,723.
    assert limits.calculate_pal_max_hp(
        metadata,
        level=80,
        hp_iv=29,
        soul_rank=20,
        condensation_rank=5,
        friendship_points=10_000,
        awakening=False,
    ) == 18_723


def test_derived_stats_include_only_self_passive_effects(catalog) -> None:
    state = {
        "character_id": "BOSS_KingWhale_otomo",
        "level": 80,
        "hp_iv": 29,
        "attack_iv": 50,
        "defense_iv": 60,
        "condensation_rank": 5,
        "soul_hp": 20,
        "soul_attack": 20,
        "soul_defense": 20,
        "soul_work_speed": 20,
        "friendship_points": 10_000,
        "awakening": False,
        "passive_skills": ["WorldTreeAura", "Legend", "CraftSpeed_up2"],
    }

    assert limits.calculate_pal_derived_stats(state, catalog) == {
        "max_hp": 24_340,
        "attack": 2_724,
        "defense": 3_868,
        "work_speed": 235,
    }


def test_derived_stats_fail_closed_per_malformed_stat() -> None:
    test_catalog = catalog_module.GameDataCatalog(
        character_ids=frozenset({"TestPal"}),
        passive_skill_ids=frozenset({"BrokenHP"}),
        active_skill_ids=frozenset({"NoneSkill"}),
        character_metadata={
            "TestPal": {
                "stats": {
                    "hp": 100,
                    "shot_attack": 100,
                    "defense": 100,
                    "craft_speed": 100,
                },
                "scaling": {"hp": 100, "attack": 100, "defense": 100},
            }
        },
        passive_skill_metadata={
            "BrokenHP": {
                "efftype1": "EPalPassiveSkillEffectType::MaxHP",
                "effect1": "not-a-number",
                "target_type1": "EPalPassiveSkillEffectTargetType::ToSelf",
                "efftype2": "EPalPassiveSkillEffectType::CraftSpeed",
                "effect2": 20.0,
                "target_type2": "EPalPassiveSkillEffectTargetType::ToSelf",
            }
        },
    )
    state = {
        "character_id": "TestPal",
        "level": 10,
        "passive_skills": ["BrokenHP"],
    }

    result = limits.calculate_pal_derived_stats(state, test_catalog)

    assert result["max_hp"] is None
    assert isinstance(result["attack"], int)
    assert isinstance(result["defense"], int)
    assert isinstance(result["work_speed"], int)


def test_unknown_passive_makes_all_derived_values_unknown(catalog) -> None:
    result = limits.calculate_pal_derived_stats(
        {
            "character_id": "SheepBall",
            "level": 10,
            "passive_skills": ["FutureBuildUnknownPassive"],
        },
        catalog,
    )

    assert result == {
        "max_hp": None,
        "attack": None,
        "defense": None,
        "work_speed": None,
    }


def test_static_config_defaults_are_safe_build_fallbacks() -> None:
    config = config_module.ToolConfig()
    bundled = json.loads(
        (ROOT / "uid_pal_editor_config.json").read_text(encoding="utf-8")
    )

    assert config.max_exp == 144_829_235
    assert config.max_hp == config_module.SIGNED_INT64_MAX // config_module.FIXED_POINT_SCALE
    assert bundled["max_exp"] == config.max_exp
    assert bundled["max_hp"] == config.max_hp


def test_static_hp_fallback_covers_catalog_wide_formula_envelope(catalog) -> None:
    strongest_hp_passives = [
        "WorldTreeAura",
        "HP_ACC_up4",
        "HP_ACC_up3",
        "HP_ACC_up2",
    ]
    passive_percent = limits.self_passive_max_hp_percent(
        strongest_hp_passives, catalog.passive_skill_metadata
    )
    assert passive_percent == 90.0

    calculated = []
    for character_id in catalog.character_ids:
        metadata = catalog.character_data(character_id)
        try:
            calculated.append(
                limits.calculate_pal_max_hp(
                    metadata,
                    level=80,
                    hp_iv=100,
                    soul_rank=20,
                    condensation_rank=5,
                    friendship_points=200_000,
                    awakening=True,
                    passive_percent=passive_percent,
                )
            )
        except ValueError:
            # The generic Human catalog placeholder has no stat table.
            continue

    assert max(calculated) == 107_616
    assert config_module.ToolConfig().max_hp >= max(calculated)
