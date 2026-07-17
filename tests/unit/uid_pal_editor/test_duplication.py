from __future__ import annotations

import copy
import uuid
from collections.abc import Mapping

import pytest

from tests.dynamic_importer import import_from


duplication = import_from("uid_pal_editor.duplication")
pals = import_from("uid_pal_editor.pals")

TARGET = "01234567000000000000000000000000"
OTHER = "AF066608000000000000000000000000"
PARTY = "11111111111111111111111111111111"
PAL_BOX = "22222222222222222222222222222222"
GUILD = "55555555555555555555555555555555"
SOURCE = "A0000000000000000000000000000001"
BOX_ONE = "A0000000000000000000000000000002"
BOX_TWO = "A0000000000000000000000000000003"
NEW = "B0000000000000000000000000000001"
IMPORTED_IDENTITY = "00000000000000000000000000000001"


def prop(value, property_type="StructProperty"):
    return {"type": property_type, "id": None, "value": value}


def array_prop(values, array_type="NameProperty"):
    return {
        "type": "ArrayProperty",
        "array_type": array_type,
        "id": None,
        "value": {"values": values},
    }


def slot_id(container_id, slot_index):
    return prop(
        {
            "ContainerId": prop({"ID": prop(container_id)}),
            "SlotIndex": prop(slot_index, "IntProperty"),
        }
    )


def character_entry(instance_id, container_id, slot_index):
    save_parameter = {
        "OwnerPlayerUId": prop(TARGET),
        "OldOwnerPlayerUIds": array_prop(
            [IMPORTED_IDENTITY, TARGET], "StructProperty"
        ),
        "SlotId": slot_id(container_id, slot_index),
        "CharacterID": prop("BOSS_YakushimaBoss001", "NameProperty"),
        "Level": prop({"type": "None", "value": 65}, "ByteProperty"),
        "PassiveSkillList": array_prop(["CraftSpeed_up2"]),
        "EquipWaza": array_prop(
            ["EPalWazaID::Unique_Yakushima_EyeTossin"], "EnumProperty"
        ),
        "Talent_HP": prop({"type": "None", "value": 75}, "ByteProperty"),
        "Talent_Shot": prop({"type": "None", "value": 78}, "ByteProperty"),
        "Talent_Defense": prop(
            {"type": "None", "value": 90}, "ByteProperty"
        ),
        "UnknownPalworld10Field": prop(
            {"nested": [1, {"opaque": b"\x01\x02\x03"}]}, "StructProperty"
        ),
    }
    return {
        "key": {
            "PlayerUId": prop(IMPORTED_IDENTITY),
            "InstanceId": prop(instance_id),
            "DebugName": prop("", "StrProperty"),
        },
        "value": {
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "object": {"SaveParameter": prop(save_parameter)},
                    "unknown_bytes": [9, 8, 7],
                    "group_id": GUILD,
                    "trailing_bytes": [6, 5],
                },
            },
            "UnrecognizedSibling": {"keep": True},
        },
    }


def slot(slot_index, instance_id, *, identity=IMPORTED_IDENTITY):
    return {
        "SlotIndex": prop(slot_index, "IntProperty"),
        "RawData": {
            "type": "ArrayProperty",
            "value": {
                "player_uid": identity,
                "instance_id": instance_id,
                "permission_tribe_id": 17,
                "unknown_bytes": [4, 3, 2, 1],
            },
        },
        "CustomVersionData": {"opaque": b"custom-version"},
    }


def container(container_id, slots, capacity):
    return {
        "key": {"ID": prop(container_id)},
        "value": {
            "bReferenceSlot": prop(False, "BoolProperty"),
            "Slots": array_prop(slots, "StructProperty"),
            "SlotNum": prop(capacity, "IntProperty"),
            "UnknownContainerField": {"do_not_change": [1, 2, 3]},
        },
    }


def fixture_data(*, box_capacity=4, box_indices=(0, 2)):
    source_entry = character_entry(SOURCE, PARTY, 0)
    source_slot = slot(0, SOURCE)
    party = container(PARTY, [source_slot], 5)
    box_ids = (BOX_ONE, BOX_TWO)
    box_slots = [
        slot(index, box_ids[position], identity="0" * 32)
        for position, index in enumerate(box_indices)
    ]
    box = container(PAL_BOX, box_slots, box_capacity)
    source_handle = {
        "guid": IMPORTED_IDENTITY,
        "instance_id": SOURCE,
        "unknown_handle_field": {"keep": "unchanged"},
    }
    group = {
        "key": GUILD,
        "value": {
            "RawData": {
                "value": {
                    "group_type": "EPalGroupType::Guild",
                    "group_id": GUILD,
                    "players": [{"player_uid": TARGET}],
                    "individual_character_handle_ids": [source_handle],
                    "unknown_group_field": ["preserve", 42],
                }
            }
        },
    }
    level = {
        "properties": {
            "worldSaveData": {
                "value": {
                    "CharacterSaveParameterMap": {"value": [source_entry]},
                    "CharacterContainerSaveData": {"value": [party, box]},
                    "GroupSaveDataMap": {"value": [group]},
                }
            }
        }
    }
    player = {
        "properties": {
            "SaveData": {
                "value": {
                    "PlayerUId": prop(TARGET),
                    "OtomoCharacterContainerId": prop({"ID": prop(PARTY)}),
                    "PalStorageContainerId": prop({"ID": prop(PAL_BOX)}),
                }
            }
        }
    }
    records = pals.extract_owned_pals(level, player, TARGET)
    assert [record.instance_id for record in records] == [SOURCE]
    return level, player, records


def world(level):
    return level["properties"]["worldSaveData"]["value"]


def raw_save_parameter(entry):
    return entry["value"]["RawData"]["value"]["object"]["SaveParameter"][
        "value"
    ]


def normalized(value):
    return import_from("uid_pal_editor.identifiers", "normalize_uid")(value)


def all_reference_locations(level, instance_id):
    data = world(level)
    found = []
    for entry in data["CharacterSaveParameterMap"]["value"]:
        if normalized(entry["key"]["InstanceId"]["value"]) == instance_id:
            found.append("character")
    for entry in data["CharacterContainerSaveData"]["value"]:
        for value in entry["value"]["Slots"]["value"]["values"]:
            if normalized(value["RawData"]["value"]["instance_id"]) == instance_id:
                found.append("slot")
    for entry in data["GroupSaveDataMap"]["value"]:
        for value in entry["value"]["RawData"]["value"][
            "individual_character_handle_ids"
        ]:
            if normalized(value["instance_id"]) == instance_id:
                found.append("group")
    return found


def test_duplicate_uses_first_slotnum_gap_and_preserves_unknown_data():
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)

    result = duplication.duplicate_owned_pal(
        level,
        player,
        records,
        TARGET,
        SOURCE,
        uuid_factory=lambda: uuid.UUID(hex=NEW),
    )

    assert result.source_instance_id == SOURCE
    assert result.new_instance_id == NEW
    assert result.target_container_id == PAL_BOX
    assert result.container_id == PAL_BOX
    assert result.slot_index == 1
    assert result.group_id == GUILD
    assert result.record.instance_id == NEW
    assert result.record.location == "PalBox"
    assert all_reference_locations(level, NEW) == ["character", "slot", "group"]

    data = world(level)
    clone = data["CharacterSaveParameterMap"]["value"][-1]
    clone_parameter = raw_save_parameter(clone)
    assert clone_parameter["SlotId"]["value"]["ContainerId"]["value"]["ID"][
        "value"
    ] == PAL_BOX
    assert clone_parameter["SlotId"]["value"]["SlotIndex"]["value"] == 1
    assert clone_parameter["UnknownPalworld10Field"] == raw_save_parameter(
        baseline["properties"]["worldSaveData"]["value"][
            "CharacterSaveParameterMap"
        ]["value"][0]
    )["UnknownPalworld10Field"]
    assert clone_parameter["UnknownPalworld10Field"] is not raw_save_parameter(
        data["CharacterSaveParameterMap"]["value"][0]
    )["UnknownPalworld10Field"]

    cloned_slot = data["CharacterContainerSaveData"]["value"][1]["value"][
        "Slots"
    ]["value"]["values"][-1]
    cloned_handle = data["GroupSaveDataMap"]["value"][0]["value"]["RawData"][
        "value"
    ]["individual_character_handle_ids"][-1]
    assert normalized(clone["key"]["PlayerUId"]["value"]) == IMPORTED_IDENTITY
    assert normalized(cloned_slot["RawData"]["value"]["player_uid"]) == IMPORTED_IDENTITY
    assert normalized(cloned_handle["guid"]) == IMPORTED_IDENTITY
    assert cloned_slot["RawData"]["value"]["permission_tribe_id"] == 17
    assert cloned_handle["unknown_handle_field"] == {"keep": "unchanged"}

    # Remove only the three appended nodes.  The complete pre-existing graph,
    # including opaque/unknown fields, must then be byte-for-byte-data equal.
    data["CharacterSaveParameterMap"]["value"].pop()
    data["CharacterContainerSaveData"]["value"][1]["value"]["Slots"]["value"][
        "values"
    ].pop()
    data["GroupSaveDataMap"]["value"][0]["value"]["RawData"]["value"][
        "individual_character_handle_ids"
    ].pop()
    assert level == baseline


def test_pal_box_free_slot_count_uses_declared_slots_not_owned_record_count():
    level, player, _records = fixture_data(box_capacity=6, box_indices=(1, 4))

    assert duplication.pal_box_free_slot_count(level, player) == 4


def test_duplicate_rejects_readonly_record_without_mutation():
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)
    records[0].readonly = True

    with pytest.raises(duplication.PalDuplicationError, match="読取専用"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_non_owner_record_without_mutation():
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)
    records[0].owner_uid = OTHER

    with pytest.raises(duplication.PalDuplicationError, match="所有者"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_accepts_uid_from_individual_id_when_direct_uid_is_absent():
    level, player, records = fixture_data()
    save_data = player["properties"]["SaveData"]["value"]
    save_data.pop("PlayerUId")
    save_data["IndividualId"] = prop(
        {"PlayerUId": prop(TARGET), "InstanceId": prop("C" * 32)}
    )

    result = duplication.duplicate_owned_pal(
        level,
        player,
        records,
        TARGET,
        SOURCE,
        uuid_factory=lambda: uuid.UUID(hex=NEW),
    )

    assert result.new_instance_id == NEW
    assert result.record.location == "PalBox"


def test_duplicate_uses_slotnum_and_rejects_full_box():
    level, player, records = fixture_data(box_capacity=2, box_indices=(0, 1))
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalBoxFullError, match="空きがありません"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_duplicate_slot_index():
    level, player, records = fixture_data(box_capacity=4, box_indices=(0, 2))
    data = world(level)
    box_slots = data["CharacterContainerSaveData"]["value"][1]["value"]["Slots"][
        "value"
    ]["values"]
    box_slots[1]["SlotIndex"]["value"] = 0
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="重複したSlotIndex"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_instance_id_collision_in_any_reference():
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="すでに使用"):
        duplication.duplicate_owned_pal(
            level,
            player,
            records,
            TARGET,
            SOURCE,
            uuid_factory=lambda: uuid.UUID(hex=BOX_ONE),
        )

    assert level == baseline


@pytest.mark.parametrize("factory", [lambda: "not-a-guid", lambda: "0" * 32])
def test_duplicate_rejects_invalid_new_instance_id(factory):
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError):
        duplication.duplicate_owned_pal(
            level,
            player,
            records,
            TARGET,
            SOURCE,
            uuid_factory=factory,
        )

    assert level == baseline


def test_duplicate_rejects_inconsistent_composite_handle_identity():
    level, player, records = fixture_data()
    data = world(level)
    data["GroupSaveDataMap"]["value"][0]["value"]["RawData"]["value"][
        "individual_character_handle_ids"
    ][0]["guid"] = "0" * 32
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="識別子"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_duplicate_source_group_handle():
    level, player, records = fixture_data()
    handles = world(level)["GroupSaveDataMap"]["value"][0]["value"]["RawData"][
        "value"
    ]["individual_character_handle_ids"]
    handles.append(copy.deepcopy(handles[0]))
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="一意"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_non_guild_group_without_mutation():
    level, player, records = fixture_data()
    group_raw = world(level)["GroupSaveDataMap"]["value"][0]["value"][
        "RawData"
    ]["value"]
    group_raw["group_type"] = "EPalGroupType::Organization"
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="ギルドではない"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rejects_player_missing_from_source_guild():
    level, player, records = fixture_data()
    group_raw = world(level)["GroupSaveDataMap"]["value"][0]["value"][
        "RawData"
    ]["value"]
    group_raw["players"] = [{"player_uid": OTHER}]
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="所属ギルド"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline


def test_duplicate_rolls_back_all_three_appends_on_postvalidation_failure(
    monkeypatch,
):
    level, player, records = fixture_data()
    baseline = copy.deepcopy(level)

    def fail_after_append(*args, **kwargs):
        raise RuntimeError("injected post-validation failure")

    monkeypatch.setattr(duplication, "extract_owned_pals", fail_after_append)
    with pytest.raises(duplication.PalDuplicationError, match="取り消しました"):
        duplication.duplicate_owned_pal(
            level,
            player,
            records,
            TARGET,
            SOURCE,
            uuid_factory=lambda: uuid.UUID(hex=NEW),
        )

    assert level == baseline


def test_duplicate_rejects_mismatched_declared_slot_without_mutation():
    level, player, records = fixture_data()
    raw_save_parameter(world(level)["CharacterSaveParameterMap"]["value"][0])[
        "SlotId"
    ]["value"]["SlotIndex"]["value"] = 4
    baseline = copy.deepcopy(level)

    with pytest.raises(duplication.PalDuplicationError, match="一致しません"):
        duplication.duplicate_owned_pal(level, player, records, TARGET, SOURCE)

    assert level == baseline
