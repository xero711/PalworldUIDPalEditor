from __future__ import annotations

import copy

from tests.dynamic_importer import import_from


pals = import_from("uid_pal_editor.pals")
editing = import_from("uid_pal_editor.editing")
properties = import_from("uid_pal_editor.properties")

TARGET = "01234567000000000000000000000000"
OTHER = "AF066608000000000000000000000000"
PARTY = "11111111111111111111111111111111"
PAL_BOX = "22222222222222222222222222222222"
BASE_CONTAINER = "33333333333333333333333333333333"
OTHER_CONTAINER = "44444444444444444444444444444444"
GUILD = "55555555555555555555555555555555"
BASE = "66666666666666666666666666666666"


def prop(value, property_type="StructProperty"):
    return {"type": property_type, "id": None, "value": value}


def byte_prop(value):
    return prop({"type": "None", "value": value}, "ByteProperty")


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


def character_entry(
    instance_id,
    *,
    owner=None,
    old_owners=(),
    container_id=None,
    slot_index=0,
    is_player=False,
    character_id="SheepBall",
):
    save_parameter = {
        "CharacterID": prop(character_id, "NameProperty"),
        "Level": byte_prop(12),
        "PassiveSkillList": array_prop(["Passive_A"]),
        "EquipWaza": array_prop(["EPalWazaID::Waza_A"], "EnumProperty"),
        "Talent_HP": byte_prop(10),
        "Talent_Shot": byte_prop(20),
        "Talent_Defense": byte_prop(30),
        "GotWorkSuitabilityAddRankList": properties.make_work_suitability_property(
            {"Handcraft": 2, "Mining": 4}
        ),
    }
    if owner is not None:
        save_parameter["OwnerPlayerUId"] = prop(owner)
    if old_owners:
        save_parameter["OldOwnerPlayerUIds"] = array_prop(
            list(old_owners), "StructProperty"
        )
    if container_id is not None:
        save_parameter["SlotId"] = slot_id(container_id, slot_index)
    if is_player:
        save_parameter["IsPlayer"] = prop(True, "BoolProperty")

    return {
        "key": {
            "PlayerUId": prop(TARGET if is_player else "0" * 32),
            "InstanceId": prop(instance_id),
        },
        "value": {
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "object": {
                        "SaveParameter": prop(save_parameter),
                    },
                    "group_id": GUILD,
                },
            }
        },
    }


def container_entry(container_id, instances):
    slots = []
    for slot_index, instance_id in instances:
        slots.append(
            {
                "SlotIndex": prop(slot_index, "IntProperty"),
                "RawData": {
                    "type": "ArrayProperty",
                    "value": {
                        "player_uid": "0" * 32,
                        "instance_id": instance_id,
                        "permission_tribe_id": 0,
                    },
                },
            }
        )
    return {
        "key": {"ID": prop(container_id)},
        "value": {
            "Slots": {"type": "ArrayProperty", "value": {"values": slots}},
            "SlotNum": prop(100, "IntProperty"),
        },
    }


def fixture_data():
    ids = {
        "party": "A0000000000000000000000000000001",
        "box": "A0000000000000000000000000000002",
        "unslotted": "A0000000000000000000000000000003",
        "base_history": "A0000000000000000000000000000004",
        "base_shared": "A0000000000000000000000000000005",
        "other_player": "A0000000000000000000000000000006",
        "other_owned": "A0000000000000000000000000000007",
        "player": "A0000000000000000000000000000008",
    }
    characters = [
        character_entry(
            ids["party"], owner=TARGET, container_id=PARTY, slot_index=0
        ),
        character_entry(ids["box"], container_id=PAL_BOX, slot_index=4),
        character_entry(ids["unslotted"], owner=TARGET),
        character_entry(
            ids["base_history"],
            old_owners=(OTHER, TARGET),
            container_id=BASE_CONTAINER,
            slot_index=1,
        ),
        character_entry(
            ids["base_shared"], container_id=BASE_CONTAINER, slot_index=2
        ),
        character_entry(
            ids["other_player"], owner=OTHER, container_id=OTHER_CONTAINER
        ),
        character_entry(
            ids["other_owned"],
            owner=TARGET,
            container_id=OTHER_CONTAINER,
            slot_index=1,
        ),
        character_entry(ids["player"], is_player=True),
    ]
    containers = [
        container_entry(PARTY, [(0, ids["party"])]),
        container_entry(PAL_BOX, [(4, ids["box"])]),
        container_entry(
            BASE_CONTAINER,
            [(1, ids["base_history"]), (2, ids["base_shared"])],
        ),
        container_entry(
            OTHER_CONTAINER,
            [(0, ids["other_player"]), (1, ids["other_owned"])],
        ),
    ]
    group = {
        "key": GUILD,
        "value": {
            "RawData": {
                "value": {
                    "group_type": "EPalGroupType::Guild",
                    "group_id": GUILD,
                    "players": [{"player_uid": TARGET}],
                    "base_ids": [BASE],
                }
            }
        },
    }
    base = {
        "key": BASE,
        "value": {
            "RawData": {
                "value": {
                    "id": BASE,
                    "group_id_belong_to": GUILD,
                }
            },
            "WorkerDirector": {
                "value": {
                    "RawData": {"value": {"container_id": BASE_CONTAINER}}
                }
            },
        },
    }
    level = {
        "properties": {
            "worldSaveData": {
                "value": {
                    "CharacterSaveParameterMap": {"value": characters},
                    "CharacterContainerSaveData": {"value": containers},
                    "GroupSaveDataMap": {"value": [group]},
                    "BaseCampSaveData": {"value": [base]},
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
    return level, player, ids


def test_player_container_ids_and_slot_index():
    level, player, ids = fixture_data()
    container_ids = pals.get_player_container_ids(player)
    assert container_ids.party_container_id == PARTY
    assert container_ids.pal_box_container_id == PAL_BOX

    index = pals.index_character_container_slots(level)
    assert index[ids["party"]][0].container_id == PARTY
    assert index[ids["party"]][0].slot_index == 0
    assert index[ids["base_shared"]][0].container_id == BASE_CONTAINER


def test_extract_owned_pals_separates_strict_and_inferred_base_matches():
    level, player, ids = fixture_data()
    result = pals.extract_owned_pals(
        level,
        player,
        f"UID{TARGET}",
        include_base_workers=True,
        include_shared_base_workers=True,
    )
    by_id = {record.instance_id: record for record in result}

    assert set(by_id) == {
        ids["party"],
        ids["box"],
        ids["unslotted"],
        ids["base_history"],
        ids["base_shared"],
        ids["other_owned"],
    }
    assert by_id[ids["party"]].location == "Party"
    assert by_id[ids["party"]].match_reason == "owner_uid+player_container"
    assert by_id[ids["party"]].readonly is False

    assert by_id[ids["box"]].location == "PalBox"
    assert by_id[ids["box"]].match_reason == "player_container_owner_missing"
    assert by_id[ids["box"]].confidence == "medium"
    assert by_id[ids["box"]].readonly is True

    assert by_id[ids["unslotted"]].location == "Unslotted"
    assert by_id[ids["unslotted"]].owner_uid == TARGET

    assert by_id[ids["other_owned"]].location == "Other"
    assert by_id[ids["other_owned"]].match_reason == "owner_uid"
    assert by_id[ids["other_owned"]].readonly is False

    history = by_id[ids["base_history"]]
    assert history.location == "BaseWorker"
    assert history.match_reason == "guild_base_worker+old_owner_history"
    assert history.confidence == "low"
    assert history.readonly is True
    assert history.guild_id == GUILD
    assert history.base_camp_id == BASE

    shared = by_id[ids["base_shared"]]
    assert shared.match_reason == "guild_base_worker_shared"
    assert shared.readonly is True

    exported = by_id[ids["party"]].to_dict()
    assert exported["pal_instance_id"] == ids["party"]
    assert exported["work_suitability_added_ranks"] == {
        "Handcraft": 2,
        "Mining": 4,
    }
    assert "entry" not in exported
    assert "save_parameter" not in exported


def test_extract_owned_pals_defaults_to_canonical_captured_records_only():
    level, player, ids = fixture_data()
    result = pals.extract_owned_pals(level, player, TARGET)

    assert {record.instance_id for record in result} == {
        ids["party"],
        ids["box"],
        ids["unslotted"],
        ids["other_owned"],
    }
    assert all(not record.match_reason.startswith("guild_base_worker") for record in result)


def test_exactly_owned_base_worker_remains_visible_without_inference_opt_in():
    level, player, ids = fixture_data()
    world = level["properties"]["worldSaveData"]["value"]
    owned_id = "A0000000000000000000000000000099"
    world["CharacterSaveParameterMap"]["value"].append(
        character_entry(
            owned_id,
            owner=TARGET,
            container_id=BASE_CONTAINER,
            slot_index=9,
        )
    )
    world["CharacterContainerSaveData"]["value"][2]["value"]["Slots"]["value"][
        "values"
    ].append(
        {
            "SlotIndex": prop(9, "IntProperty"),
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "player_uid": "0" * 32,
                    "instance_id": owned_id,
                    "permission_tribe_id": 0,
                },
            },
        }
    )

    result = pals.extract_owned_pals(level, player, TARGET)
    owned = next(record for record in result if record.instance_id == owned_id)
    assert owned.location == "BaseWorker"
    assert owned.match_reason == "owner_uid+guild_base_worker"
    assert owned.readonly is False


def test_container_and_base_references_are_merged_not_emitted_as_extra_pals():
    level, player, ids = fixture_data()
    world = level["properties"]["worldSaveData"]["value"]
    base_slots = world["CharacterContainerSaveData"]["value"][2]["value"]["Slots"][
        "value"
    ]["values"]
    base_slots.append(
        {
            "SlotIndex": prop(99, "IntProperty"),
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "player_uid": "0" * 32,
                    "instance_id": ids["party"],
                    "permission_tribe_id": 0,
                },
            },
        }
    )

    result = pals.extract_owned_pals(level, player, TARGET)
    matches = [record for record in result if record.instance_id == ids["party"]]
    assert len(matches) == 1
    assert matches[0].location == "Party"
    assert len(matches[0].container_refs) == 2
    assert "multiple_container_slot_references" in matches[0].reference_warnings


def test_duplicate_character_map_instance_id_is_one_readonly_diagnostic_record():
    level, player, ids = fixture_data()
    world = level["properties"]["worldSaveData"]["value"]
    duplicate = copy.deepcopy(world["CharacterSaveParameterMap"]["value"][0])
    duplicate["value"]["RawData"]["value"]["object"]["SaveParameter"]["value"][
        "CharacterID"
    ]["value"] = "Anubis"
    world["CharacterSaveParameterMap"]["value"].append(duplicate)

    result = pals.extract_owned_pals(level, player, TARGET)
    matches = [record for record in result if record.instance_id == ids["party"]]

    assert len(matches) == 1
    assert matches[0].readonly is True
    assert matches[0].confidence == "low"
    assert matches[0].match_reason.startswith("duplicate_character_entries+")
    assert matches[0].character_entry_indexes == (0, 8)
    assert "duplicate_character_map_instance_id" in matches[0].reference_warnings
    snapshot = editing.snapshot_pal(matches[0])
    assert snapshot["readonly"] is True
    assert snapshot["readonly_metadata"]["character_entry_indexes"] == [0, 8]
    assert "duplicate_character_map_instance_id" in snapshot["readonly_metadata"][
        "reference_warnings"
    ]


def test_duplicate_physical_slot_reference_is_merged_and_reported():
    level, player, ids = fixture_data()
    world = level["properties"]["worldSaveData"]["value"]
    party_slots = world["CharacterContainerSaveData"]["value"][0]["value"]["Slots"][
        "value"
    ]["values"]
    party_slots.append(copy.deepcopy(party_slots[0]))

    result = pals.extract_owned_pals(level, player, TARGET)
    matches = [record for record in result if record.instance_id == ids["party"]]

    assert len(matches) == 1
    assert len(matches[0].container_refs) == 2
    assert "duplicate_container_slot_reference" in matches[0].reference_warnings


def test_extract_owned_pals_can_hide_unattributed_shared_base_workers():
    level, player, ids = fixture_data()
    result = pals.extract_owned_pals(
        level,
        player,
        TARGET,
        include_base_workers=True,
        include_shared_base_workers=False,
    )
    result_ids = {record.instance_id for record in result}
    assert ids["base_history"] in result_ids
    assert ids["base_shared"] not in result_ids
