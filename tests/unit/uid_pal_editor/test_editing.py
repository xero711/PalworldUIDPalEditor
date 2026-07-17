from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.dynamic_importer import import_from


catalog_module = import_from("uid_pal_editor.catalog")
config_module = import_from("uid_pal_editor.config")
editing = import_from("uid_pal_editor.editing")
properties = import_from("uid_pal_editor.properties")

GameDataCatalog = catalog_module.GameDataCatalog
load_game_data_catalog = catalog_module.load_game_data_catalog
ToolConfig = config_module.ToolConfig
PalOwnerMismatchError = editing.PalOwnerMismatchError
PalReadOnlyError = editing.PalReadOnlyError
PalValidationError = editing.PalValidationError
apply_import_payload = editing.apply_import_payload
apply_patch_to_pal = editing.apply_patch_to_pal
snapshot_pal = editing.snapshot_pal


TARGET = "UID01234567000000000000000000000000"
TARGET_HEX = TARGET[3:]
OTHER = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
INSTANCE_ONE = "11111111111111111111111111111111"
INSTANCE_TWO = "22222222222222222222222222222222"
CONTAINER = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"


@pytest.fixture
def catalog() -> GameDataCatalog:
    return GameDataCatalog(
        character_ids=frozenset({"SheepBall", "FireKirin"}),
        passive_skill_ids=frozenset(
            {"Runner", "Artisan", "RanchMaster", "InternalPartnerEffect"}
        ),
        active_skill_ids=frozenset(
            {"FireBall", "PowerShot", "Unique_FireKirin_Test"}
        ),
        character_metadata={
            "SheepBall": {
                "work_suitabilities": {"Handcraft": 1, "MonsterFarm": 1},
                "stats": {
                    "hp": 100,
                    "shot_attack": 100,
                    "defense": 100,
                    "craft_speed": 100,
                },
                "scaling": {"hp": 100, "attack": 100, "defense": 100},
            },
            "FireKirin": {
                "work_suitabilities": {"EmitFlame": 2},
                "stats": {
                    "hp": 100,
                    "shot_attack": 100,
                    "defense": 100,
                    "craft_speed": 100,
                },
                "scaling": {"hp": 100, "attack": 100, "defense": 100},
            },
        },
        passive_skill_metadata={
            # Empty effect tables are still known passives.  Including them
            # lets HP validation calculate a deterministic maximum instead of
            # correctly failing closed as it would for a future unknown ID.
            "Runner": {
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
            },
            "Artisan": {
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
            },
            "RanchMaster": {
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
                "efftype1": (
                    "EPalPassiveSkillEffectType::"
                    "WorkSuitabilityAddRank_MonsterFarm"
                ),
                "effect1": 2.0,
                "target_type1": "EPalPassiveSkillEffectTargetType::ToSelf",
            },
            "InternalPartnerEffect": {
                "category": "EPalPassiveCategory::SortNotDisplayable",
            },
        },
        displayable_passive_ids=frozenset({"Runner", "Artisan", "RanchMaster"}),
        learnsets={
            "SheepBall": (
                {"WazaID": "EPalWazaID::FireBall", "source": "levelup"},
            ),
            "FireKirin": (
                {
                    "WazaID": "EPalWazaID::Unique_FireKirin_Test",
                    "source": "levelup",
                },
            ),
        },
        manifest={"safe_universal_active_skills": ["PowerShot"]},
    )


def _byte(value: int) -> dict:
    return {
        "id": None,
        "type": "ByteProperty",
        "value": {"type": "None", "value": value},
    }


def _array(array_type: str, values: list[str]) -> dict:
    return {
        "id": None,
        "type": "ArrayProperty",
        "array_type": array_type,
        "value": {"values": values},
    }


def _fixed_point(value: int) -> dict:
    return {
        "id": None,
        "type": "StructProperty",
        "struct_type": "FixedPoint64",
        "value": {
            "Value": {"id": None, "type": "Int64Property", "value": value}
        },
    }


def _raw(owner: str = TARGET_HEX) -> dict:
    return {
        "NickName": {"id": None, "type": "StrProperty", "value": "Fluffy"},
        "CharacterID": {
            "id": None,
            "type": "NameProperty",
            "value": "SheepBall",
        },
        "Level": _byte(5),
        "Exp": {"id": None, "type": "Int64Property", "value": 1234},
        "Hp": _fixed_point(12_500),
        "Gender": {
            "id": None,
            "type": "EnumProperty",
            "value": {
                "type": "EPalGenderType",
                "value": "EPalGenderType::Female",
            },
        },
        "Talent_HP": _byte(10),
        "Talent_Melee": _byte(20),
        "Talent_Shot": _byte(30),
        "Talent_Defense": _byte(40),
        "Rank": _byte(2),
        "Rank_HP": _byte(1),
        "Rank_Attack": _byte(2),
        "Rank_Defence": _byte(3),
        "Rank_CraftSpeed": _byte(4),
        "PassiveSkillList": _array("NameProperty", ["Runner"]),
        "EquipWaza": _array("EnumProperty", ["EPalWazaID::FireBall"]),
        "MasteredWaza": _array("EnumProperty", ["EPalWazaID::PowerShot"]),
        "GotWorkSuitabilityAddRankList": properties.make_work_suitability_property(
            {"Handcraft": 2}
        ),
        "OwnedTime": {
            "id": None,
            "type": "StructProperty",
            "struct_type": "DateTime",
            "value": 638_000_000_000_000_000,
        },
        "OwnerPlayerUId": {
            "id": None,
            "type": "StructProperty",
            "struct_type": "Guid",
            "value": owner,
        },
    }


def _record(
    instance_id: str = INSTANCE_ONE,
    owner: str = TARGET_HEX,
    *,
    readonly: bool = False,
    location: str = "PalBox",
    confidence: str = "high",
    match_reason: str = "owner_uid+player_container",
) -> SimpleNamespace:
    return SimpleNamespace(
        pal_instance_id=instance_id,
        instance_id=instance_id,
        owner_uid=owner,
        container_id=CONTAINER,
        slot_index=7,
        location=location,
        readonly=readonly,
        confidence=confidence,
        match_reason=match_reason,
        source_path=".worldSaveData.CharacterSaveParameterMap.value[0]",
        save_parameter=_raw(owner),
    )


def test_snapshot_is_json_safe_and_converts_fixed_point_hp(catalog) -> None:
    record = _record()

    value = snapshot_pal(record, catalog)

    assert value["pal_instance_id"] == INSTANCE_ONE
    assert value["owner_uid"] == TARGET_HEX
    assert value["nickname"] == "Fluffy"
    assert value["character_id"] == "SheepBall"
    assert value["hp"] == 12.5
    assert value["hp_iv"] == 10
    assert value["attack_iv"] == 30
    assert value["soul_defense"] == 3
    assert tuple(value["work_suitability"]) == properties.WORK_SUITABILITY_ORDER
    assert len(value["work_suitability"]) == 13
    assert value["work_suitability"]["Handcraft"] == 3
    assert value["work_suitability"]["MonsterFarm"] == 1
    assert value["readonly_metadata"]["work_suitability_added_ranks"][
        "Handcraft"
    ] == 2
    assert value["owned_time"]["iso"] is not None
    assert value["readonly_metadata"]["raw_field_types"]["Exp"] == "Int64Property"
    json.dumps(value)


def test_patch_preserves_existing_wrappers_and_returns_diff(catalog) -> None:
    record = _record()
    level_wrapper = record.save_parameter["Level"]
    hp_wrapper = record.save_parameter["Hp"]
    passive_wrapper = record.save_parameter["PassiveSkillList"]

    result = apply_patch_to_pal(
        record,
        {
            "Level": 9,
            "HP": 20.125,
            "PassiveSkillList": ["Artisan"],
            "EquipWaza": ["PowerShot"],
            "Gender": "Male",
        },
        TARGET,
        ToolConfig(),
        catalog,
    )

    assert record.save_parameter["Level"] is level_wrapper
    assert record.save_parameter["Hp"] is hp_wrapper
    assert record.save_parameter["PassiveSkillList"] is passive_wrapper
    assert level_wrapper["type"] == "ByteProperty"
    assert hp_wrapper["value"]["Value"]["type"] == "Int64Property"
    assert hp_wrapper["value"]["Value"]["value"] == 20_125
    assert passive_wrapper["value"]["values"] == ["Artisan"]
    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::PowerShot"
    ]
    assert record.save_parameter["Gender"]["value"]["value"] == (
        "EPalGenderType::Male"
    )
    assert set(result.diff) == {
        "level",
        "hp",
        "passive_skills",
        "active_skills",
        "gender",
    }


def test_only_known_safe_missing_wrappers_are_created(catalog) -> None:
    record = _record()
    for key in ("NickName", "PassiveSkillList", "Rank_HP"):
        record.save_parameter.pop(key)

    apply_patch_to_pal(
        record,
        {"nickname": "New", "passive_skills": ["Runner"], "soul_hp": 8},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["NickName"]["type"] == "StrProperty"
    assert record.save_parameter["PassiveSkillList"]["array_type"] == "NameProperty"
    assert record.save_parameter["Rank_HP"]["type"] == "ByteProperty"

    before = deepcopy(record.save_parameter)
    record.save_parameter.pop("Talent_HP")
    before_without_talent = deepcopy(record.save_parameter)
    with pytest.raises(PalValidationError, match="Talent_HPが存在しない"):
        apply_patch_to_pal(record, {"hp_iv": 50}, TARGET, catalog=catalog)
    assert record.save_parameter == before_without_talent
    assert before != before_without_talent


def test_new_known_equipped_skill_is_merged_into_existing_mastered(catalog) -> None:
    record = _record()
    mastered_wrapper = record.save_parameter["MasteredWaza"]
    mastered_wrapper["value"]["values"] = []

    result = apply_patch_to_pal(
        record,
        {
            "active_skills": [
                "EPalWazaID::FireBall",
                "EPalWazaID::PowerShot",
            ]
        },
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["MasteredWaza"] is mastered_wrapper
    assert mastered_wrapper["value"]["values"] == ["EPalWazaID::PowerShot"]
    assert set(result.diff) == {"active_skills", "mastered_skills"}


def test_new_known_equip_creates_mastered_without_normalizing_existing_unique(
    catalog,
) -> None:
    unique_catalog = GameDataCatalog(
        character_ids=catalog.character_ids,
        passive_skill_ids=catalog.passive_skill_ids,
        active_skill_ids=catalog.active_skill_ids | {"Unique_TestBoss_Roar"},
        learnsets=catalog.learnsets,
        manifest=catalog.manifest,
    )
    record = _record()
    record.save_parameter["EquipWaza"]["value"]["values"] = [
        "EPalWazaID::Unique_TestBoss_Roar"
    ]
    record.save_parameter.pop("MasteredWaza")

    result = apply_patch_to_pal(
        record,
        {
            "active_skills": [
                "EPalWazaID::Unique_TestBoss_Roar",
                "PowerShot",
            ]
        },
        TARGET,
        catalog=unique_catalog,
    )

    mastered = record.save_parameter["MasteredWaza"]
    assert mastered["type"] == "ArrayProperty"
    assert mastered["array_type"] == "EnumProperty"
    assert mastered["value"]["values"] == ["EPalWazaID::PowerShot"]
    assert "EPalWazaID::Unique_TestBoss_Roar" not in mastered["value"]["values"]
    assert set(result.diff) == {"active_skills", "mastered_skills"}


def test_explicit_mastered_order_and_removals_are_respected_before_equip_merge(
    catalog,
) -> None:
    record = _record()
    record.save_parameter["MasteredWaza"]["value"]["values"] = [
        "EPalWazaID::FireBall"
    ]

    apply_patch_to_pal(
        record,
        {
            "active_skills": ["FireBall", "PowerShot"],
            "mastered_skills": [],
        },
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["MasteredWaza"]["value"]["values"] == [
        "EPalWazaID::PowerShot"
    ]


def test_existing_equips_are_not_backfilled_when_only_reordered(catalog) -> None:
    record = _record()
    record.save_parameter["EquipWaza"]["value"]["values"] = [
        "EPalWazaID::FireBall",
        "EPalWazaID::PowerShot",
    ]
    record.save_parameter["MasteredWaza"]["value"]["values"] = []

    result = apply_patch_to_pal(
        record,
        {"active_skills": ["PowerShot", "FireBall"]},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["MasteredWaza"]["value"]["values"] == []
    assert set(result.diff) == {"active_skills"}


def test_new_unknown_equip_is_not_implicitly_added_to_mastered(catalog) -> None:
    record = _record()
    record.save_parameter.pop("MasteredWaza")

    result = apply_patch_to_pal(
        record,
        {"active_skills": ["FireBall", "FutureActive"]},
        TARGET,
        config=ToolConfig(allow_unknown_active_skills=True),
        catalog=catalog,
    )

    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::FireBall",
        "EPalWazaID::FutureActive",
    ]
    assert "MasteredWaza" not in record.save_parameter
    assert set(result.diff) == {"active_skills"}


def test_auto_mastered_merge_preflights_malformed_wrapper_atomically(catalog) -> None:
    record = _record()
    record.save_parameter["MasteredWaza"] = {
        "id": None,
        "type": "StructProperty",
        "value": {},
    }
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match="MasteredWaza"):
        apply_patch_to_pal(
            record,
            {"active_skills": ["FireBall", "PowerShot"]},
            TARGET,
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_explicit_mastered_removal_does_not_delete_existing_equip(catalog) -> None:
    record = _record()
    record.save_parameter["MasteredWaza"]["value"]["values"] = [
        "EPalWazaID::FireBall",
        "EPalWazaID::PowerShot",
    ]

    result = apply_patch_to_pal(
        record,
        {"mastered_skills": ["PowerShot"]},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::FireBall"
    ]
    assert record.save_parameter["MasteredWaza"]["value"]["values"] == [
        "EPalWazaID::PowerShot"
    ]
    assert set(result.diff) == {"mastered_skills"}


def test_oversized_existing_mastered_list_is_preserved_on_unrelated_edit(catalog) -> None:
    record = _record()
    skills = [f"EPalWazaID::FutureSkill_{index:03d}" for index in range(513)]
    wrapper = record.save_parameter["MasteredWaza"]
    wrapper["value"]["values"] = list(skills)

    result = apply_patch_to_pal(
        record,
        {"mastered_skills": list(skills), "nickname": "Legacy Pal"},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["MasteredWaza"] is wrapper
    assert wrapper["value"]["values"] == skills
    assert set(result.diff) == {"nickname"}


def test_modified_oversized_mastered_list_is_rejected_atomically(catalog) -> None:
    record = _record()
    skills = [f"EPalWazaID::FutureSkill_{index:03d}" for index in range(513)]
    record.save_parameter["MasteredWaza"]["value"]["values"] = list(skills)
    before = deepcopy(record.save_parameter)
    changed = list(skills)
    changed[-1] = "EPalWazaID::DifferentFutureSkill"

    with pytest.raises(PalValidationError, match="512"):
        apply_patch_to_pal(
            record,
            {"mastered_skills": changed, "nickname": "Must Not Apply"},
            TARGET,
            config=ToolConfig(allow_unknown_active_skills=True),
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_mastered_list_accepts_exactly_512_entries_in_advanced_mode(catalog) -> None:
    record = _record()
    skills = [f"EPalWazaID::FutureSkill_{index:03d}" for index in range(512)]

    result = apply_patch_to_pal(
        record,
        {"mastered_skills": skills},
        TARGET,
        config=ToolConfig(allow_unknown_active_skills=True),
        catalog=catalog,
    )

    assert result.changed
    assert record.save_parameter["MasteredWaza"]["value"]["values"] == skills


def test_palworld_1_0_awakening_and_friendship_use_stable_wrappers(catalog) -> None:
    record = _record()
    assert "bIsAwakening" not in record.save_parameter
    assert "FriendshipPoint" not in record.save_parameter

    result = apply_patch_to_pal(
        record,
        {"awakening": True, "friendship_points": 200_000},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["bIsAwakening"] == {
        "id": None,
        "type": "BoolProperty",
        "value": True,
    }
    assert record.save_parameter["FriendshipPoint"] == {
        "id": None,
        "type": "IntProperty",
        "value": 200_000,
    }
    assert set(result.diff) == {"awakening", "friendship_points"}
    snapshot = snapshot_pal(record, catalog)
    assert snapshot["awakening"] is True
    assert snapshot["friendship_points"] == 200_000


@pytest.mark.parametrize("source", ["missing", "null"])
def test_optional_false_awakening_is_semantic_noop_without_relaxing_hp_guard(
    catalog, source
) -> None:
    record = _record()
    # Deliberately retain a legacy/current HP far above the known formula.
    # The absent/null false flag is not a real max-HP input change and must not
    # force an unrelated Pal to be clamped merely by a full JSON round-trip.
    record.save_parameter["Hp"] = _fixed_point(999_999_000)
    if source == "null":
        record.save_parameter["bIsAwakening"] = {
            "id": None,
            "type": "BoolProperty",
            "value": None,
        }
    before = deepcopy(record.save_parameter)

    result = apply_patch_to_pal(
        record,
        {"awakening": False},
        TARGET,
        catalog=catalog,
    )

    assert result.changed is False
    assert result.diff == {}
    assert record.save_parameter == before


def test_null_awakening_is_noop_only_when_optional_wrapper_is_missing(catalog) -> None:
    missing = _record()
    missing.save_parameter["Hp"] = _fixed_point(999_999_000)
    missing_before = deepcopy(missing.save_parameter)

    result = apply_patch_to_pal(
        missing,
        {"awakening": None},
        TARGET,
        catalog=catalog,
    )

    assert result.changed is False
    assert missing.save_parameter == missing_before

    present = _record()
    present.save_parameter["bIsAwakening"] = {
        "id": None,
        "type": "BoolProperty",
        "value": None,
    }
    present_before = deepcopy(present.save_parameter)
    with pytest.raises(PalValidationError, match="awakening"):
        apply_patch_to_pal(
            present,
            {"awakening": None},
            TARGET,
            catalog=catalog,
        )
    assert present.save_parameter == present_before


def test_true_awakening_still_requires_safe_current_hp(catalog) -> None:
    record = _record()
    record.save_parameter["Hp"] = _fixed_point(999_999_000)
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match="HP"):
        apply_patch_to_pal(
            record,
            {"awakening": True},
            TARGET,
            catalog=catalog,
        )

    assert record.save_parameter == before
    assert "bIsAwakening" not in record.save_parameter


@pytest.mark.parametrize(
    "patch",
    [
        {"awakening": 1},
        {"friendship_points": -1},
        {"friendship_points": 2_147_483_648},
        {"favorite_index": 4},
    ],
)
def test_palworld_1_0_fields_are_validated_atomically(catalog, patch) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)
    with pytest.raises(PalValidationError):
        apply_patch_to_pal(record, patch, TARGET, catalog=catalog)
    assert record.save_parameter == before


def test_friendship_preserves_existing_value_above_configured_edit_cap(catalog) -> None:
    record = _record()
    record.save_parameter["FriendshipPoint"] = {
        "id": None,
        "type": "IntProperty",
        "value": 300_000,
    }

    unchanged = apply_patch_to_pal(
        record,
        {"friendship_points": 300_000},
        TARGET,
        config=ToolConfig(max_friendship_points=250_000),
        catalog=catalog,
    )
    assert not unchanged.changed
    with pytest.raises(PalValidationError, match="範囲"):
        apply_patch_to_pal(
            record,
            {"friendship_points": 300_001},
            TARGET,
            config=ToolConfig(max_friendship_points=250_000),
            catalog=catalog,
        )

    reduced = apply_patch_to_pal(
        record,
        {"friendship_points": 250_000},
        TARGET,
        config=ToolConfig(max_friendship_points=250_000),
        catalog=catalog,
    )
    assert reduced.changed
    assert record.save_parameter["FriendshipPoint"]["value"] == 250_000


def test_friendship_high_int64_noop_does_not_touch_wrapper(catalog) -> None:
    record = _record()
    wrapper = {
        "id": None,
        "type": "Int64Property",
        "value": 2_147_483_648,
    }
    record.save_parameter["FriendshipPoint"] = wrapper

    result = apply_patch_to_pal(
        record,
        {"friendship_points": 2_147_483_648, "level": 6},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["FriendshipPoint"] is wrapper
    assert wrapper["value"] == 2_147_483_648
    assert set(result.diff) == {"level"}


@pytest.mark.parametrize("points", [-1, -1_000, -10_000])
def test_existing_negative_friendship_noop_preserves_wrapper(catalog, points) -> None:
    record = _record()
    wrapper = {
        "id": None,
        "type": "Int64Property",
        "value": points,
    }
    record.save_parameter["FriendshipPoint"] = wrapper

    result = apply_patch_to_pal(
        record,
        {"friendship_points": points, "level": 6},
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["FriendshipPoint"] is wrapper
    assert wrapper["value"] == points
    assert set(result.diff) == {"level"}


def test_friendship_boolean_is_never_equal_to_integer(catalog) -> None:
    record = _record()
    record.save_parameter["FriendshipPoint"] = {
        "id": None,
        "type": "IntProperty",
        "value": 1,
    }
    with pytest.raises(PalValidationError, match="整数"):
        apply_patch_to_pal(
            record, {"friendship_points": True}, TARGET, catalog=catalog
        )


def test_work_suitability_uses_effective_rank_and_converts_to_added_rank(catalog) -> None:
    record = _record()
    record.save_parameter["Rank"] = _byte(1)
    assert snapshot_pal(record, catalog)["work_suitability"]["Handcraft"] == 3

    result = apply_patch_to_pal(
        record,
        {"work_suitability": {"Handcraft": 10}},
        TARGET,
        catalog=catalog,
    )

    assert result.changed
    assert editing.get_work_suitability(record.save_parameter) == {"Handcraft": 9}
    assert snapshot_pal(record, catalog)["work_suitability"]["Handcraft"] == 10
    with pytest.raises(PalValidationError, match="範囲"):
        apply_patch_to_pal(
            record,
            {"work_suitability": {"Handcraft": 11}},
            TARGET,
            catalog=catalog,
        )


def test_work_suitability_includes_passive_effect_value(catalog) -> None:
    record = _record()
    record.save_parameter["Rank"] = _byte(1)
    record.save_parameter["PassiveSkillList"]["value"]["values"] = ["RanchMaster"]
    item = record.save_parameter["GotWorkSuitabilityAddRankList"]["value"]["values"][0]
    item["WorkSuitability"]["value"]["value"] = (
        "EPalWorkSuitability::MonsterFarm"
    )

    assert snapshot_pal(record, catalog)["work_suitability"]["MonsterFarm"] == 5
    apply_patch_to_pal(
        record,
        {"work_suitability": {"MonsterFarm": 10}},
        TARGET,
        catalog=catalog,
    )
    assert editing.get_work_suitability(record.save_parameter) == {"MonsterFarm": 7}


def test_work_suitability_creates_missing_property_and_all_thirteen_entries(
    catalog,
) -> None:
    record = _record()
    del record.save_parameter["GotWorkSuitabilityAddRankList"]
    assert "work_suitability" not in snapshot_pal(record, catalog)["readonly_fields"]

    desired = {key: 10 for key in properties.WORK_SUITABILITY_ORDER}
    result = apply_patch_to_pal(
        record,
        {"work_suitability": desired},
        TARGET,
        catalog=catalog,
    )

    assert result.changed
    stored = editing.get_work_suitability(record.save_parameter)
    assert tuple(stored) == properties.WORK_SUITABILITY_ORDER
    assert len(stored) == 13
    assert all(rank <= 10 for rank in stored.values())
    assert snapshot_pal(record, catalog)["work_suitability"] == desired
    assert properties.work_suitability_structure_issues(record.save_parameter) == ()


def test_malformed_work_suitability_is_readonly_and_patch_is_atomic(catalog) -> None:
    record = _record()
    prop = record.save_parameter["GotWorkSuitabilityAddRankList"]
    prop["value"]["future_metadata"] = {"preserve": True}
    before = deepcopy(record.save_parameter)

    snapshot = snapshot_pal(record, catalog)
    assert "work_suitability" in snapshot["readonly_fields"]
    assert "unknown_work_suitability_array_fields" in snapshot[
        "readonly_metadata"
    ]["work_suitability_edit_issues"]
    with pytest.raises(PalValidationError, match="読取専用"):
        apply_patch_to_pal(
            record,
            {"work_suitability": {"Mining": 10}},
            TARGET,
            catalog=catalog,
        )
    assert record.save_parameter == before


def test_work_suitability_uses_fixed_game_cap_even_if_config_is_lower(catalog) -> None:
    record = _record()
    config = ToolConfig(max_work_suitability_rank=1)
    result = apply_patch_to_pal(
        record,
        {"work_suitability": {"Mining": 10}},
        TARGET,
        config=config,
        catalog=catalog,
    )
    assert result.changed
    with pytest.raises(PalValidationError, match="0～10"):
        apply_patch_to_pal(
            record,
            {"work_suitability": {"Mining": 11}},
            TARGET,
            config=config,
            catalog=catalog,
        )


def test_condensed_pal_work_suitability_remains_writable(catalog) -> None:
    record = _record()
    snapshot = snapshot_pal(record, catalog)

    assert "work_suitability" not in snapshot["readonly_fields"]
    assert snapshot["readonly_metadata"]["work_suitability_exact"] is True
    assert snapshot["readonly_metadata"]["work_suitability_edit_issues"] == []
    result = apply_patch_to_pal(
        record,
        {"work_suitability": {"Handcraft": 4}},
        TARGET,
        catalog=catalog,
    )
    assert result.changed
    assert snapshot_pal(record, catalog)["work_suitability"]["Handcraft"] == 4


def test_work_suitability_caps_inherent_rank_before_inverse_conversion() -> None:
    boundary_catalog = GameDataCatalog(
        character_ids=frozenset({"SheepBall"}),
        passive_skill_ids=frozenset({"Runner"}),
        active_skill_ids=frozenset({"FireBall"}),
        character_metadata={
            "SheepBall": {
                "work_suitabilities": {"Handcraft": 9},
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
            "Runner": {
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
                "efftype1": (
                    "EPalPassiveSkillEffectType::"
                    "WorkSuitabilityAddRank_Handcraft"
                ),
                "effect1": 2.0,
                "target_type1": "EPalPassiveSkillEffectTargetType::ToSelf",
            }
        },
        displayable_passive_ids=frozenset({"Runner"}),
    )
    record = _record()
    record.save_parameter["Rank"] = _byte(1)
    record.save_parameter["PassiveSkillList"]["value"]["values"] = []
    rank = record.save_parameter["GotWorkSuitabilityAddRankList"]["value"]["values"][0][
        "Rank"
    ]
    rank["value"] = 0

    result = apply_patch_to_pal(
        record,
        {
            "passive_skills": ["Runner"],
            "work_suitability": {"Handcraft": 10},
        },
        TARGET,
        catalog=boundary_catalog,
    )

    assert result.changed
    assert editing.get_work_suitability(record.save_parameter) == {"Handcraft": 0}
    effective = snapshot_pal(record, boundary_catalog)["work_suitability"]
    assert effective["Handcraft"] == 10
    assert len(effective) == 13


def test_unknown_work_suitability_key_is_preserved_but_readonly(catalog) -> None:
    record = _record()
    record.save_parameter["Rank"] = _byte(1)
    item = record.save_parameter["GotWorkSuitabilityAddRankList"]["value"]["values"][0]
    item["WorkSuitability"]["value"]["value"] = (
        "EPalWorkSuitability::FutureWork"
    )
    before = deepcopy(record.save_parameter)
    snapshot = snapshot_pal(record, catalog)

    assert "work_suitability" in snapshot["readonly_fields"]
    assert snapshot["readonly_metadata"]["work_suitability_added_ranks"][
        "FutureWork"
    ] == 2
    assert "FutureWork" not in snapshot["work_suitability"]
    with pytest.raises(PalValidationError, match="不明なwork_suitabilityキー"):
        apply_patch_to_pal(
            record,
            {"work_suitability": {"FutureWork": 3}},
            TARGET,
            catalog=catalog,
        )
    assert record.save_parameter == before


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"level": 0}, "levelは1～"),
        ({"level": 81}, "levelは1～"),
        ({"hp_iv": 101}, "hp_ivは0～"),
        ({"soul_hp": 21}, "soul_hpは0～"),
        ({"condensation_rank": 0}, "condensation_rankは1～"),
        ({"hp": -1}, "hpは0～"),
        ({"passive_skills": ["DoesNotExist"]}, "不明なパッシブ"),
        ({"active_skills": ["DoesNotExist"]}, "不明なアクティブ"),
    ],
)
def test_validation_rejects_dangerous_values(catalog, patch, message) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match=message):
        apply_patch_to_pal(record, patch, TARGET, catalog=catalog)

    assert record.save_parameter == before


def test_custom_config_cannot_raise_game_soul_limit(catalog) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match="soul_hpは0～20"):
        apply_patch_to_pal(
            record,
            {"soul_hp": 21},
            TARGET,
            ToolConfig(max_soul_rank=99),
            catalog,
        )

    assert record.save_parameter == before


def test_unknown_skill_ids_require_advanced_config(catalog) -> None:
    record = _record()
    config = ToolConfig(
        allow_unknown_passive_skills=True,
        allow_unknown_active_skills=True,
    )

    apply_patch_to_pal(
        record,
        {
            "passive_skills": ["FuturePassive"],
            "active_skills": ["FutureActive"],
        },
        TARGET,
        config,
        catalog,
    )

    assert record.save_parameter["PassiveSkillList"]["value"]["values"] == [
        "FuturePassive"
    ]
    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::FutureActive"
    ]


def test_existing_unknown_skill_ids_are_preserved_when_known_skills_change(catalog) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = [
        "FuturePassive",
        "Runner",
    ]
    record.save_parameter["EquipWaza"]["value"]["values"] = [
        "EPalWazaID::FutureActive",
        "EPalWazaID::FireBall",
    ]

    apply_patch_to_pal(
        record,
        {
            "passive_skills": ["FuturePassive", "Artisan"],
            "active_skills": ["EPalWazaID::FutureActive", "PowerShot"],
        },
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["PassiveSkillList"]["value"]["values"] == [
        "FuturePassive",
        "Artisan",
    ]
    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::FutureActive",
        "EPalWazaID::PowerShot",
    ]


@pytest.mark.parametrize("field", ["active_skills", "mastered_skills"])
def test_known_species_incompatible_active_is_rejected_even_in_advanced_mode(
    catalog, field: str
) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match="SheepBallで使用可能"):
        apply_patch_to_pal(
            record,
            {
                "nickname": "Must not leak",
                field: ["Unique_FireKirin_Test"],
            },
            TARGET,
            config=ToolConfig(allow_unknown_active_skills=True),
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_existing_known_incompatible_active_is_preserved_exactly(catalog) -> None:
    record = _record()
    record.save_parameter["EquipWaza"]["value"]["values"] = [
        "EPalWazaID::Unique_FireKirin_Test"
    ]

    apply_patch_to_pal(
        record,
        {
            "active_skills": ["Unique_FireKirin_Test", "PowerShot"],
            "nickname": "Safe legacy Pal",
        },
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::Unique_FireKirin_Test",
        "EPalWazaID::PowerShot",
    ]


def test_existing_internal_passive_is_preserved_but_cannot_be_newly_added(
    catalog,
) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = [
        "InternalPartnerEffect"
    ]

    apply_patch_to_pal(
        record,
        {"passive_skills": ["InternalPartnerEffect", "Artisan"]},
        TARGET,
        catalog=catalog,
    )
    assert record.save_parameter["PassiveSkillList"]["value"]["values"] == [
        "InternalPartnerEffect",
        "Artisan",
    ]

    fresh = _record()
    before = deepcopy(fresh.save_parameter)
    with pytest.raises(PalValidationError, match="SheepBallで使用可能"):
        apply_patch_to_pal(
            fresh,
            {"passive_skills": ["InternalPartnerEffect"]},
            TARGET,
            config=ToolConfig(allow_unknown_passive_skills=True),
            catalog=catalog,
        )
    assert fresh.save_parameter == before


def test_skill_validation_uses_projected_character_id_independent_of_key_order(
    catalog,
) -> None:
    record = _record()

    result = apply_patch_to_pal(
        record,
        {
            # Deliberately precedes character_id. The new FireKirin-only skill
            # must still be checked against the post-patch species.
            "active_skills": ["FireBall", "Unique_FireKirin_Test"],
            "character_id": "FireKirin",
        },
        TARGET,
        catalog=catalog,
    )

    assert result.changed
    assert record.save_parameter["CharacterID"]["value"] == "FireKirin"
    assert record.save_parameter["EquipWaza"]["value"]["values"] == [
        # FireBall is incompatible with FireKirin but existed in the source,
        # so its exact serialized form remains preservation-only.
        "EPalWazaID::FireBall",
        "EPalWazaID::Unique_FireKirin_Test",
    ]
    assert "EPalWazaID::Unique_FireKirin_Test" in record.save_parameter[
        "MasteredWaza"
    ]["value"]["values"]


def test_existing_unknown_skill_cannot_be_duplicated_without_advanced_config(catalog) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = ["FuturePassive"]

    with pytest.raises(PalValidationError, match="同じスキルID.*重複"):
        apply_patch_to_pal(
            record,
            {"passive_skills": ["FuturePassive", "FuturePassive"]},
            TARGET,
            catalog=catalog,
        )


@pytest.mark.parametrize(
    ("field", "skills", "japanese_label"),
    [
        ("passive_skills", ["Runner", "Runner"], "パッシブスキル"),
        (
            "active_skills",
            ["FireBall", "EPalWazaID::FireBall"],
            "装備中のアクティブスキル",
        ),
        (
            "mastered_skills",
            ["PowerShot", "EPalWazaID::PowerShot"],
            "習得済みアクティブスキル",
        ),
    ],
)
def test_duplicate_skill_ids_are_rejected_atomically(
    catalog, field: str, skills: list[str], japanese_label: str
) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(
        PalValidationError,
        match=rf"{japanese_label}.*同じスキルID.*重複",
    ):
        apply_patch_to_pal(
            record,
            {"nickname": "Must not leak", field: skills},
            TARGET,
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_json_import_duplicate_skill_rejects_only_that_pal_atomically(catalog) -> None:
    duplicated = _record(INSTANCE_ONE)
    valid = _record(INSTANCE_TWO)
    duplicated_before = deepcopy(duplicated.save_parameter)

    result = apply_import_payload(
        [duplicated, valid],
        [
            {
                "pal_instance_id": INSTANCE_ONE,
                "nickname": "Must not leak",
                "active_skills": ["FireBall", "EPalWazaID::FireBall"],
            },
            {"pal_instance_id": INSTANCE_TWO, "nickname": "Valid change"},
        ],
        TARGET,
        catalog=catalog,
    )

    assert duplicated.save_parameter == duplicated_before
    assert valid.save_parameter["NickName"]["value"] == "Valid change"
    assert result.applied_count == 1
    assert result.changed_count == 1
    assert result.skipped_count == 1
    assert any(
        "装備中のアクティブスキル" in warning
        and "同じスキルID" in warning
        and "重複" in warning
        for warning in result.warnings
    )


def test_readonly_and_inferred_base_workers_cannot_be_edited(catalog) -> None:
    readonly = _record(readonly=True)
    with pytest.raises(PalReadOnlyError):
        apply_patch_to_pal(readonly, {"level": 10}, TARGET, catalog=catalog)

    inferred = _record(
        location="BaseWorker",
        confidence="low",
        match_reason="guild_base_worker_shared",
    )
    with pytest.raises(PalReadOnlyError):
        apply_patch_to_pal(inferred, {"level": 10}, TARGET, catalog=catalog)

    # An exact owner match at a base is not inferred and remains editable.
    strict = _record(
        location="BaseWorker",
        confidence="high",
        match_reason="owner_uid+guild_base_worker",
    )
    apply_patch_to_pal(strict, {"level": 10}, TARGET, catalog=catalog)
    assert strict.save_parameter["Level"]["value"]["value"] == 10


def test_missing_explicit_owner_is_exposed_as_readonly(catalog) -> None:
    record = _record(owner=None)
    assert snapshot_pal(record)["readonly"] is True
    with pytest.raises(PalOwnerMismatchError):
        apply_patch_to_pal(record, {"level": 10}, TARGET, catalog=catalog)


def test_atomic_preflight_prevents_partial_change(catalog) -> None:
    record = _record()
    record.save_parameter["Hp"] = {"type": "StructProperty", "value": {}}
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError):
        apply_patch_to_pal(
            record,
            {"level": 20, "hp": 100},
            TARGET,
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_full_snapshot_roundtrip_does_not_invent_unchanged_array(catalog) -> None:
    record = _record()
    record.save_parameter.pop("MasteredWaza")
    before = deepcopy(record.save_parameter)

    result = apply_patch_to_pal(
        record, snapshot_pal(record, catalog), TARGET, catalog=catalog
    )

    assert not result.changed
    assert record.save_parameter == before
    assert "MasteredWaza" not in record.save_parameter


def test_import_never_changes_other_owner_and_warns_for_missing_ids(catalog) -> None:
    owned = _record(INSTANCE_ONE)
    other = _record(INSTANCE_TWO, OTHER)
    other_before = deepcopy(other.save_parameter)

    result = apply_import_payload(
        [owned, other],
        [
            {"pal_instance_id": INSTANCE_ONE, "level": 12},
            {"pal_instance_id": INSTANCE_TWO, "level": 55},
            {"pal_instance_id": "33333333333333333333333333333333", "level": 8},
        ],
        TARGET,
        catalog=catalog,
    )

    assert owned.save_parameter["Level"]["value"]["value"] == 12
    assert other.save_parameter == other_before
    assert result.applied_count == 1
    assert result.changed_count == 1
    assert result.skipped_count == 2
    assert any("対象UID" in warning and "一致しません" in warning for warning in result.warnings)
    assert any("見つかりません" in warning for warning in result.warnings)
    assert all("スキップしました" in warning for warning in result.warnings)
    assert all("Skipped" not in warning for warning in result.warnings)


def test_import_duplicate_instance_id_skips_every_occurrence(catalog) -> None:
    record = _record(INSTANCE_ONE)
    before = deepcopy(record.save_parameter)

    result = apply_import_payload(
        [record],
        [
            {"pal_instance_id": INSTANCE_ONE, "level": 12},
            {"pal_instance_id": INSTANCE_ONE, "level": 13},
        ],
        TARGET,
        catalog=catalog,
    )

    assert record.save_parameter == before
    assert result.applied_count == 0
    assert result.changed_count == 0
    assert result.skipped_count == 2
    assert any("該当する全項目を無視" in item for item in result.warnings)
    assert all("Skipped" not in item for item in result.warnings)


def test_direct_patch_rejects_other_owner_before_mutation(catalog) -> None:
    record = _record(owner=OTHER)
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalOwnerMismatchError):
        apply_patch_to_pal(record, {"level": 10}, TARGET, catalog=catalog)

    assert record.save_parameter == before


def test_import_rejects_mismatched_root_target_uid(catalog) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalOwnerMismatchError, match="target_player_uid"):
        apply_import_payload(
            [record],
            {
                "schema_version": 1,
                "target_player_uid": "UID" + OTHER,
                "pals": [
                    {"pal_instance_id": INSTANCE_ONE, "level": 10}
                ],
            },
            TARGET,
            catalog=catalog,
        )

    assert record.save_parameter == before


def test_raw_character_map_entry_is_supported_without_palrecord(catalog) -> None:
    raw = _raw()
    entry = {
        "key": {
            "InstanceId": {
                "id": None,
                "type": "StructProperty",
                "struct_type": "Guid",
                "value": INSTANCE_ONE,
            }
        },
        "value": {
            "RawData": {
                "id": None,
                "type": "ArrayProperty",
                "array_type": "ByteProperty",
                "value": {
                    "object": {
                        "SaveParameter": {
                            "id": None,
                            "type": "StructProperty",
                            "value": raw,
                        }
                    }
                },
            }
        },
    }

    assert snapshot_pal(entry)["character_id"] == "SheepBall"
    result = apply_patch_to_pal(entry, {"level": 6}, TARGET, catalog=catalog)

    assert result.instance_id == INSTANCE_ONE
    assert raw["Level"]["value"]["value"] == 6


@pytest.fixture(scope="module")
def bundled_catalog() -> GameDataCatalog:
    root = Path(__file__).resolve().parents[3]
    return load_game_data_catalog(root / "resources" / "game_data")


def test_level_only_patch_synchronizes_exp_to_build_threshold(
    bundled_catalog,
) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = []
    level_wrapper = record.save_parameter["Level"]
    exp_wrapper = record.save_parameter["Exp"]

    result = apply_patch_to_pal(
        record, {"level": 10}, TARGET, catalog=bundled_catalog
    )

    assert record.save_parameter["Level"] is level_wrapper
    assert record.save_parameter["Exp"] is exp_wrapper
    assert level_wrapper["value"]["value"] == 10
    assert exp_wrapper["value"] == bundled_catalog.pal_total_exp(10) == 843
    assert set(result.diff) == {"level", "exp"}


def test_full_snapshot_level_change_with_unchanged_exp_synchronizes_threshold(
    bundled_catalog,
) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = []
    original_exp = record.save_parameter["Exp"]["value"]

    result = apply_patch_to_pal(
        record,
        {"level": 10, "exp": original_exp},
        TARGET,
        catalog=bundled_catalog,
    )

    assert record.save_parameter["Level"]["value"]["value"] == 10
    assert record.save_parameter["Exp"]["value"] == bundled_catalog.pal_total_exp(10)
    assert set(result.diff) == {"level", "exp"}


def test_level_change_cannot_auto_generate_exp_above_configured_cap(
    bundled_catalog,
) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match="levelは1～4"):
        apply_patch_to_pal(
            record,
            {"level": 10},
            TARGET,
            config=ToolConfig(max_exp=100),
            catalog=bundled_catalog,
        )

    assert record.save_parameter == before


def test_explicit_inconsistent_level_and_exp_are_rejected_atomically(
    bundled_catalog,
) -> None:
    record = _record()
    before = deepcopy(record.save_parameter)

    with pytest.raises(PalValidationError, match=r"レベル10のexpを.*範囲"):
        apply_patch_to_pal(
            record,
            {"nickname": "Must not leak", "level": 10, "exp": 0},
            TARGET,
            catalog=bundled_catalog,
        )

    assert record.save_parameter == before


def test_current_hp_accepts_exact_calculated_max_and_rejects_one_step_over(
    bundled_catalog,
) -> None:
    record = _record()
    record.save_parameter["PassiveSkillList"]["value"]["values"] = []
    maximum = editing.calculate_pal_derived_stats(
        snapshot_pal(record, bundled_catalog), bundled_catalog
    )["max_hp"]
    assert isinstance(maximum, int)

    accepted = apply_patch_to_pal(
        record,
        {"hp": maximum},
        TARGET,
        config=ToolConfig(),
        catalog=bundled_catalog,
    )
    assert accepted.diff["hp"]["after"] == maximum

    before = deepcopy(record.save_parameter)
    with pytest.raises(PalValidationError, match="ゲーム計算上の最大HP"):
        apply_patch_to_pal(
            record,
            {"hp": maximum + 0.001},
            TARGET,
            config=ToolConfig(),
            catalog=bundled_catalog,
        )
    assert record.save_parameter == before


def test_lowering_max_hp_requires_safe_current_hp_in_same_atomic_patch(
    bundled_catalog,
) -> None:
    record = _record()
    raw = record.save_parameter
    raw["PassiveSkillList"]["value"]["values"] = []
    raw["Level"]["value"]["value"] = bundled_catalog.max_level
    raw["Exp"]["value"] = bundled_catalog.max_pal_exp
    high_state = snapshot_pal(record, bundled_catalog)
    high_max = editing.calculate_pal_derived_stats(
        high_state, bundled_catalog
    )["max_hp"]
    assert isinstance(high_max, int)
    raw["Hp"] = _fixed_point(high_max * 1000)

    before = deepcopy(raw)
    with pytest.raises(PalValidationError, match="同じ編集"):
        apply_patch_to_pal(
            record,
            {"level": 1},
            TARGET,
            catalog=bundled_catalog,
        )
    assert raw == before

    low_state = dict(high_state)
    low_state["level"] = 1
    low_max = editing.calculate_pal_derived_stats(low_state, bundled_catalog)[
        "max_hp"
    ]
    assert isinstance(low_max, int)
    repaired = apply_patch_to_pal(
        record,
        {"level": 1, "hp": low_max},
        TARGET,
        catalog=bundled_catalog,
    )
    assert set(repaired.diff) == {"level", "exp", "hp"}
    assert snapshot_pal(record, bundled_catalog)["hp"] == low_max


def test_json_import_skips_max_hp_reducing_patch_without_partial_mutation(
    bundled_catalog,
) -> None:
    record = _record()
    raw = record.save_parameter
    raw["PassiveSkillList"]["value"]["values"] = []
    raw["Level"]["value"]["value"] = bundled_catalog.max_level
    raw["Exp"]["value"] = bundled_catalog.max_pal_exp
    state = snapshot_pal(record, bundled_catalog)
    maximum = editing.calculate_pal_derived_stats(state, bundled_catalog)["max_hp"]
    assert isinstance(maximum, int)
    raw["Hp"] = _fixed_point(maximum * 1000)
    before = deepcopy(raw)

    result = apply_import_payload(
        [record],
        [{"pal_instance_id": INSTANCE_ONE, "nickname": "Must not leak", "level": 1}],
        TARGET,
        catalog=bundled_catalog,
    )

    assert result.applied_count == 0
    assert result.changed_count == 0
    assert result.skipped_count == 1
    assert any("同じ編集" in warning for warning in result.warnings)
    assert raw == before


@pytest.mark.parametrize(
    ("field", "raw_key"),
    [
        ("max_hp", "MaxHP"),
        ("attack", "Attack"),
        ("defense", "Defense"),
        ("work_speed", "WorkSpeed"),
    ],
)
def test_legacy_derived_wrapper_is_roundtripped_unchanged_but_not_editable(
    catalog, field: str, raw_key: str
) -> None:
    record = _record()
    wrapper = {"id": None, "type": "IntProperty", "value": 7_777}
    record.save_parameter[raw_key] = wrapper
    exported = snapshot_pal(record, catalog)

    no_op = apply_patch_to_pal(record, exported, TARGET, catalog=catalog)

    assert not no_op.changed
    assert record.save_parameter[raw_key] is wrapper
    assert wrapper["value"] == 7_777

    with pytest.raises(PalValidationError, match="直接編集できません"):
        apply_patch_to_pal(
            record,
            {field: 7_778},
            TARGET,
            catalog=catalog,
        )
    assert record.save_parameter[raw_key] is wrapper
    assert wrapper["value"] == 7_777


def test_json_import_preserves_unchanged_future_limits_while_editing_other_field(
    bundled_catalog,
) -> None:
    record = _record()
    raw = record.save_parameter
    raw["PassiveSkillList"]["value"]["values"] = []
    raw["Level"]["value"]["value"] = 100
    raw["Exp"]["value"] = bundled_catalog.max_pal_exp + 123_456
    raw["Hp"] = _fixed_point((ToolConfig().max_hp + 10_000) * 1000)
    level_wrapper = raw["Level"]
    exp_wrapper = raw["Exp"]
    hp_wrapper = raw["Hp"]
    exported = snapshot_pal(record, bundled_catalog)
    exported["nickname"] = "Legacy preserved"

    result = apply_import_payload(
        [record],
        {
            "schema_version": 1,
            "target_player_uid": TARGET,
            "pals": [exported],
        },
        TARGET,
        catalog=bundled_catalog,
    )

    assert result.applied_count == 1
    assert result.changed_count == 1
    assert set(result.results[0].diff) == {"nickname"}
    assert raw["Level"] is level_wrapper
    assert raw["Exp"] is exp_wrapper
    assert raw["Hp"] is hp_wrapper
    assert level_wrapper["value"]["value"] == 100
    assert exp_wrapper["value"] == bundled_catalog.max_pal_exp + 123_456
    assert hp_wrapper["value"]["Value"]["value"] == (
        ToolConfig().max_hp + 10_000
    ) * 1000


def test_catalog_reads_asset_ids_from_resource_shape(tmp_path: Path) -> None:
    (tmp_path / "characters.json").write_text(
        json.dumps(
            {
                "pals": [{"asset": "SheepBall", "name": "Lamball"}],
                "npcs": [{"asset": "BOSS_Test", "name": "Test"}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "skills.json").write_text(
        json.dumps(
            {
                "passives": [{"asset": "Runner", "name": "Runner"}],
                "skills": [{"asset": "FireBall", "name": "Fire Ball"}],
            }
        ),
        encoding="utf-8",
    )

    value = load_game_data_catalog(tmp_path)

    assert value.is_known_character("sheepball")
    assert value.is_known_character("BOSS_Test")
    assert value.is_known_passive("Runner")
    assert value.is_known_active("EPalWazaID::FireBall")
