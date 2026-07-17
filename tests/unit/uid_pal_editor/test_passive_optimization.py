from __future__ import annotations

import json
from collections import OrderedDict
from copy import deepcopy

import pytest

from uid_pal_editor import cli
from uid_pal_editor.catalog import load_game_data_catalog
from uid_pal_editor.passive_optimization import (
    COMBAT_CORE_PASSIVE_IDS,
    ELEMENT_EMPEROR_PASSIVE_IDS,
    EXACT_DUAL_ELEMENT_PASSIVE_IDS,
    PASSIVE_PROFILES,
    optimize_passives_export_payload,
    optimize_passives_snapshot,
    resolve_passive_profile,
)


INSTANCE_ID = "1234567890ABCDEF1234567890ABCDEF"
OTHER_INSTANCE_ID = "ABCDEF1234567890ABCDEF1234567890"


@pytest.fixture(scope="module")
def catalog():
    return load_game_data_catalog()


def _snapshot(
    *,
    character_id: str = "KabukiMan",
    instance_id: str = INSTANCE_ID,
    hp: int = 1_000,
) -> dict:
    return {
        "pal_instance_id": instance_id,
        "instance_id": instance_id,
        "readonly": False,
        "readonly_fields": [
            "pal_instance_id",
            "instance_id",
            "owner_uid",
            "max_hp",
            "attack",
            "defense",
            "work_speed",
        ],
        "character_id": character_id,
        "level": 80,
        "hp": hp,
        "hp_iv": 100,
        "melee_iv": 100,
        "attack_iv": 100,
        "defense_iv": 100,
        "condensation_rank": 5,
        "soul_hp": 20,
        "soul_attack": 20,
        "soul_defense": 20,
        "soul_work_speed": 20,
        "awakening": True,
        "friendship_points": 200_000,
        "passive_skills": ["Legend", "Rare"],
        "active_skills": [],
        "mastered_skills": [],
    }


@pytest.mark.parametrize(
    ("profile", "expected", "effect_totals"),
    [
        (
            "base",
            ("CraftSpeed_up3", "Rare", "CraftSpeed_up2", "CraftSpeed_up1"),
            {"CraftSpeed": 165.0, "ShotAttack": 15.0},
        ),
        (
            "farm",
            (
                "PAL_Sanity_Down_2",
                "PAL_FullStomach_Down_2",
                "PAL_Sanity_Down_1",
                "PAL_FullStomach_Down_1",
            ),
            {"FullStomatch_Decrease": -25.0, "Sanity_Decrease": -25.0},
        ),
        (
            "movement",
            ("Legend", "MoveSpeed_up_3", "MoveSpeed_up_2", "MoveSpeed_up_1"),
            {"Defense": 20.0, "MoveSpeed": 80.0, "ShotAttack": 20.0},
        ),
    ],
)
def test_fixed_profiles_use_requested_order_and_catalog_effects(
    catalog, profile, expected, effect_totals
) -> None:
    assert PASSIVE_PROFILES[profile] == expected

    result, summary = optimize_passives_snapshot(
        _snapshot(), profile=profile, catalog=catalog
    )

    assert result["passive_skills"] == list(expected)
    assert summary.passive_ids == expected
    assert summary.effect_totals == effect_totals
    assert all(value in catalog.selectable_passive_skill_ids for value in expected)
    assert set(summary.derived_stats) == {
        "max_hp",
        "attack",
        "defense",
        "work_speed",
    }
    assert all(isinstance(value, int) for value in summary.derived_stats.values())


def test_combat_profile_is_sustained_attack_core_plus_detected_element(catalog) -> None:
    result, summary = optimize_passives_snapshot(
        _snapshot(character_id="KabukiMan"),
        profile="combat",
        catalog=catalog,
    )

    expected = (
        "PAL_ALLAttack_up3",
        "Noukin",
        "CoolTimeReduction_Up_1",
        "ElementBoost_Fire_2_PAL",
    )
    assert COMBAT_CORE_PASSIVE_IDS == expected[:3]
    assert summary.detected_elements == ("Fire",)
    assert summary.passive_ids == expected
    assert result["passive_skills"] == list(expected)
    assert summary.effect_totals == {
        "ActiveSkillCoolTime_Decrease": 30.0,
        "CraftSpeed": -50.0,
        "Defense": 5.0,
        "ElementBoost_Fire": 30.0,
        "ShotAttack": 70.0,
    }


def test_all_nine_elements_resolve_to_their_strongest_single_element_trait(
    catalog,
) -> None:
    found: dict[str, str] = {}
    for character_id in sorted(catalog.selectable_character_ids, key=str.casefold):
        metadata = catalog.character_data(character_id) or {}
        elements = tuple((metadata.get("elements") or {}).keys())
        if len(elements) == 1:
            found.setdefault(elements[0], character_id)

    assert set(found) == set(ELEMENT_EMPEROR_PASSIVE_IDS) == {
        "Normal",
        "Fire",
        "Water",
        "Electricity",
        "Leaf",
        "Dark",
        "Dragon",
        "Earth",
        "Ice",
    }
    for element, passive_id in ELEMENT_EMPEROR_PASSIVE_IDS.items():
        resolved, detected = resolve_passive_profile(
            catalog, found[element], "combat"
        )
        assert detected == (element,)
        assert resolved == (*COMBAT_CORE_PASSIVE_IDS, passive_id)
        assert passive_id in catalog.selectable_passive_skill_ids


class _SyntheticElementCatalog:
    def __init__(self, real_catalog, elements: tuple[str, ...]):
        self._real = real_catalog
        self._elements = elements
        self.element_ids = real_catalog.element_ids

    def __getattr__(self, name):
        return getattr(self._real, name)

    def canonical_character_id(self, value: str):
        return "SyntheticPal" if value.casefold() == "syntheticpal" else None

    def is_pal_character(self, value: str):
        return value == "SyntheticPal"

    def character_data(self, value: str):
        if value != "SyntheticPal":
            return None
        return {"elements": OrderedDict((element, {}) for element in self._elements)}

    def passive_skill_ids_for_character(self, value: str):
        return (
            self._real.selectable_passive_skill_ids
            if value == "SyntheticPal"
            else frozenset()
        )


@pytest.mark.parametrize(
    ("elements", "expected"),
    [
        (("Fire", "Electricity"), "EternalFlame"),
        (("Dark", "Ice"), "Witch"),
        (("Dark", "Dragon"), "Invader"),
        (("Normal", "Leaf"), "Salvation"),
    ],
)
def test_exact_dual_elements_prefer_one_trait_covering_both(
    catalog, elements, expected
) -> None:
    proxy = _SyntheticElementCatalog(catalog, elements)

    resolved, detected = resolve_passive_profile(proxy, "SyntheticPal", "combat")

    assert detected == elements
    assert EXACT_DUAL_ELEMENT_PASSIVE_IDS[frozenset(elements)] == expected
    assert resolved == (*COMBAT_CORE_PASSIVE_IDS, expected)


def test_unmatched_dual_element_uses_catalog_primary_element(catalog) -> None:
    proxy = _SyntheticElementCatalog(catalog, ("Water", "Fire"))

    resolved, detected = resolve_passive_profile(proxy, "SyntheticPal", "combat")

    assert detected == ("Water", "Fire")
    assert resolved[-1] == "ElementBoost_Aqua_2_PAL"


def test_all_catalog_pal_forms_fail_only_when_their_attribute_is_absent(catalog) -> None:
    successful = 0
    missing_attribute = 0
    for character_id in catalog.pal_character_ids:
        metadata = catalog.character_data(character_id) or {}
        elements = tuple((metadata.get("elements") or {}).keys())
        if not elements:
            with pytest.raises(ValueError, match="属性"):
                resolve_passive_profile(catalog, character_id, "combat")
            missing_attribute += 1
            continue
        resolved, detected = resolve_passive_profile(catalog, character_id, "combat")
        assert detected == elements
        assert len(resolved) == len(set(map(str.casefold, resolved))) == 4
        assert set(resolved) <= catalog.selectable_passive_skill_ids
        successful += 1

    assert successful + missing_attribute == len(catalog.pal_character_ids) == 753
    assert successful > 700
    assert missing_attribute == 14


def test_alpha_pairs_keep_the_same_detected_elements_and_combat_trait(catalog) -> None:
    checked = 0
    all_ids = {value.casefold(): value for value in catalog.pal_character_ids}
    for normal in catalog.selectable_character_ids:
        boss = all_ids.get(("BOSS_" + normal).casefold())
        if boss is None:
            continue
        normal_data = catalog.character_data(normal) or {}
        if not (normal_data.get("elements") or {}):
            continue
        normal_profile, normal_elements = resolve_passive_profile(
            catalog, normal, "combat"
        )
        boss_profile, boss_elements = resolve_passive_profile(catalog, boss, "combat")
        assert boss_elements == normal_elements
        assert boss_profile == normal_profile
        checked += 1

    assert checked > 250


def test_optimization_clamps_invalid_current_hp_before_ui_reflection(catalog) -> None:
    snapshot = _snapshot(hp=999_999_999)

    result, summary = optimize_passives_snapshot(
        snapshot, profile="combat", catalog=catalog
    )

    assert summary.hp_adjusted is True
    assert summary.hp_before == 999_999_999
    assert isinstance(summary.derived_max_hp, int)
    assert result["hp"] == summary.hp_after == summary.derived_max_hp
    assert "hp" in summary.changed_fields


def test_optimization_fails_closed_if_required_hp_clamp_is_readonly(catalog) -> None:
    snapshot = _snapshot(hp=999_999_999)
    snapshot["readonly_fields"].append("hp")

    with pytest.raises(ValueError, match="HP"):
        optimize_passives_snapshot(snapshot, profile="base", catalog=catalog)


def test_export_optimization_changes_only_the_selected_pal(catalog) -> None:
    selected = _snapshot()
    other = _snapshot(
        character_id="Anubis",
        instance_id=OTHER_INSTANCE_ID,
        hp=800,
    )
    payload = {
        "schema_version": 1,
        "target_player_uid": "01234567000000000000000000000000",
        "pals": [selected, other],
    }
    other_before = deepcopy(other)

    result, summary = optimize_passives_export_payload(
        payload,
        INSTANCE_ID,
        profile="movement",
        catalog=catalog,
    )

    assert summary.instance_id == INSTANCE_ID
    assert result["pals"][0]["passive_skills"] == list(
        PASSIVE_PROFILES["movement"]
    )
    assert result["pals"][1] == other_before
    assert payload["pals"][0] == selected
    assert payload["pals"][1] == other


def test_cli_writes_full_payload_and_machine_readable_summary(
    catalog, tmp_path, capsys
) -> None:
    input_path = tmp_path / "input.json"
    output_path = tmp_path / "output.json"
    payload = {
        "schema_version": 1,
        "target_player_uid": "01234567000000000000000000000000",
        "pals": [_snapshot(character_id="KabukiMan")],
    }
    input_path.write_text(json.dumps(payload), encoding="utf-8")
    args = cli.build_parser().parse_args(
        [
            "optimize-passives-json",
            "--profile",
            "combat",
            "--in",
            str(input_path),
            "--out",
            str(output_path),
            "--instance-id",
            INSTANCE_ID,
        ]
    )

    assert cli.command_optimize_passives_json(args) == 0
    response = json.loads(capsys.readouterr().out)
    written = json.loads(output_path.read_text(encoding="utf-8"))

    assert response["output"] == str(output_path.resolve())
    assert response["summary"]["profile"] == "combat"
    assert response["summary"]["instance_id"] == INSTANCE_ID
    assert response["summary"]["passive_ids"] == written["pals"][0][
        "passive_skills"
    ]
    assert response["summary"]["detected_elements"] == ["Fire"]
    assert response["summary"]["effect_totals"]["ShotAttack"] == 70.0
    assert isinstance(response["summary"]["derived_stats"]["max_hp"], int)


def test_unknown_profile_and_attribute_less_form_never_mutate_input(catalog) -> None:
    snapshot = _snapshot(character_id="WorldTreeDragon")
    before = deepcopy(snapshot)

    with pytest.raises(ValueError):
        optimize_passives_snapshot(snapshot, profile="combat", catalog=catalog)
    assert snapshot == before

    with pytest.raises(ValueError):
        optimize_passives_snapshot(snapshot, profile="future", catalog=catalog)
    assert snapshot == before
