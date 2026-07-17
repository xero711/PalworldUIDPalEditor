from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.dynamic_importer import import_from


deletion = import_from("uid_pal_editor.deletion")
pals = import_from("uid_pal_editor.pals")
config = import_from("uid_pal_editor.config")
safety = import_from("uid_pal_editor.safety")
session_module = import_from("uid_pal_editor.session")

TARGET = "01234567000000000000000000000000"
OTHER_OWNER = "AF066608000000000000000000000000"
PARTY = "11111111111111111111111111111111"
PAL_BOX = "22222222222222222222222222222222"
GUILD = "55555555555555555555555555555555"
IDENTITY = "00000000000000000000000000000001"
ONE = "A0000000000000000000000000000001"
TWO = "A0000000000000000000000000000002"
THREE = "A0000000000000000000000000000003"


def prop(value, property_type="StructProperty"):
    return {"type": property_type, "id": None, "value": value}


def array_prop(values, array_type="StructProperty"):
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


def character_entry(instance_id, container_id, slot_index, character_id):
    save_parameter = {
        "OwnerPlayerUId": prop(TARGET),
        "SlotId": slot_id(container_id, slot_index),
        "CharacterID": prop(character_id, "NameProperty"),
        "NickName": prop(f"name-{character_id}", "StrProperty"),
        "Level": prop({"type": "None", "value": 20 + slot_index}, "ByteProperty"),
        "PassiveSkillList": array_prop(["CraftSpeed_up2"], "NameProperty"),
        "EquipWaza": array_prop([], "EnumProperty"),
        "UnknownPalField": {"preserve": [instance_id, b"opaque"]},
    }
    return {
        "key": {
            "PlayerUId": prop(IDENTITY),
            "InstanceId": prop(instance_id),
            "DebugName": prop("", "StrProperty"),
        },
        "value": {
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "object": {"SaveParameter": prop(save_parameter)},
                    "group_id": GUILD,
                    "unknown_bytes": [9, 8, 7],
                },
            },
            "UnknownSibling": {"keep": True},
        },
    }


def slot(slot_index, instance_id):
    return {
        "SlotIndex": prop(slot_index, "IntProperty"),
        "RawData": {
            "type": "ArrayProperty",
            "value": {
                "player_uid": IDENTITY,
                "instance_id": instance_id,
                "permission_tribe_id": 17,
            },
        },
        "UnknownSlotField": {"keep": instance_id},
    }


def container(container_id, slots, capacity):
    return {
        "key": {"ID": prop(container_id)},
        "value": {
            "Slots": array_prop(slots),
            "SlotNum": prop(capacity, "IntProperty"),
            "UnknownContainerField": [1, 2, 3],
        },
    }


def fixture_data():
    entries = [
        character_entry(ONE, PARTY, 0, "SheepBall"),
        character_entry(TWO, PAL_BOX, 2, "Anubis"),
        character_entry(THREE, PAL_BOX, 4, "BerryGoat"),
    ]
    party_slots = [slot(0, ONE)]
    box_slots = [slot(2, TWO), slot(4, THREE)]
    handles = [
        {"guid": IDENTITY, "instance_id": value, "unknown": value}
        for value in (ONE, TWO, THREE)
    ]
    level = {
        "properties": {
            "worldSaveData": {
                "value": {
                    "CharacterSaveParameterMap": {"value": entries},
                    "CharacterContainerSaveData": {
                        "value": [
                            container(PARTY, party_slots, 5),
                            container(PAL_BOX, box_slots, 30),
                        ]
                    },
                    "GroupSaveDataMap": {
                        "value": [
                            {
                                "key": GUILD,
                                "value": {
                                    "GroupType": prop(
                                        {
                                            "type": "EPalGroupType",
                                            "value": "EPalGroupType::Guild",
                                        },
                                        "EnumProperty",
                                    ),
                                    "RawData": {
                                        "value": {
                                            "group_id": GUILD,
                                            "group_type": "EPalGroupType::Guild",
                                            "players": [{"player_uid": TARGET}],
                                            "individual_character_handle_ids": handles,
                                            "UnknownGroupField": {"keep": True},
                                        }
                                    },
                                },
                            }
                        ]
                    },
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
    assert [record.instance_id for record in records] == [ONE, TWO, THREE]
    return level, player, records


def world(level):
    return level["properties"]["worldSaveData"]["value"]


def test_bulk_delete_removes_exact_three_references_and_preserves_other_nodes():
    level, _player, records = fixture_data()
    data = world(level)
    retained_entry = data["CharacterSaveParameterMap"]["value"][2]
    retained_slot = data["CharacterContainerSaveData"]["value"][1]["value"][
        "Slots"
    ]["value"]["values"][1]
    retained_handle = data["GroupSaveDataMap"]["value"][0]["value"]["RawData"][
        "value"
    ]["individual_character_handle_ids"][2]
    retained_values = deepcopy((retained_entry, retained_slot, retained_handle))

    results = deletion.delete_owned_pals(level, records, TARGET, [TWO, ONE])

    assert [result.instance_id for result in results] == [ONE, TWO]
    assert [result.character_entry_index for result in results] == [0, 1]
    assert all(len(result.character_entry_sha256) == 64 for result in results)
    assert deletion.pal_reference_counts(level, [ONE, TWO]) == {
        ONE: {"character": 0, "container_slot": 0, "group_handle": 0},
        TWO: {"character": 0, "container_slot": 0, "group_handle": 0},
    }
    assert data["CharacterSaveParameterMap"]["value"] == [retained_entry]
    assert data["CharacterContainerSaveData"]["value"][0]["value"]["Slots"][
        "value"
    ]["values"] == []
    assert data["CharacterContainerSaveData"]["value"][1]["value"]["Slots"][
        "value"
    ]["values"] == [retained_slot]
    assert data["GroupSaveDataMap"]["value"][0]["value"]["RawData"]["value"][
        "individual_character_handle_ids"
    ] == [retained_handle]
    assert (retained_entry, retained_slot, retained_handle) == retained_values


def test_bulk_delete_rejects_readonly_or_foreign_owner_without_mutation():
    level, _player, records = fixture_data()
    baseline = deepcopy(level)
    records[0].readonly = True

    with pytest.raises(deletion.PalDeletionError, match="読取専用"):
        deletion.delete_owned_pals(level, records, TARGET, [ONE])
    assert level == baseline

    records[0].readonly = False
    records[0].owner_uid = OTHER_OWNER
    with pytest.raises(deletion.PalDeletionError, match="所有者"):
        deletion.delete_owned_pals(level, records, TARGET, [ONE])
    assert level == baseline


@pytest.mark.parametrize(
    "corrupt",
    ["duplicate_character", "duplicate_slot", "declared_slot", "missing_handle", "identity"],
)
def test_bulk_delete_fails_closed_for_ambiguous_reference_graph(corrupt):
    level, _player, records = fixture_data()
    data = world(level)
    if corrupt == "duplicate_character":
        data["CharacterSaveParameterMap"]["value"].append(
            deepcopy(data["CharacterSaveParameterMap"]["value"][0])
        )
    elif corrupt == "duplicate_slot":
        duplicate = deepcopy(
            data["CharacterContainerSaveData"]["value"][0]["value"]["Slots"][
                "value"
            ]["values"][0]
        )
        duplicate["SlotIndex"]["value"] = 1
        data["CharacterContainerSaveData"]["value"][0]["value"]["Slots"][
            "value"
        ]["values"].append(duplicate)
    elif corrupt == "declared_slot":
        data["CharacterSaveParameterMap"]["value"][0]["value"]["RawData"][
            "value"
        ]["object"]["SaveParameter"]["value"]["SlotId"]["value"]["SlotIndex"][
            "value"
        ] = 4
    elif corrupt == "missing_handle":
        handles = data["GroupSaveDataMap"]["value"][0]["value"]["RawData"][
            "value"
        ]["individual_character_handle_ids"]
        handles[:] = [item for item in handles if item["instance_id"] != ONE]
    else:
        data["CharacterContainerSaveData"]["value"][0]["value"]["Slots"][
            "value"
        ]["values"][0]["RawData"]["value"]["player_uid"] = OTHER_OWNER
    baseline = deepcopy(level)

    with pytest.raises(deletion.PalDeletionError):
        deletion.delete_owned_pals(level, records, TARGET, [ONE])

    assert level == baseline


def test_bulk_delete_preflights_every_target_before_first_removal():
    level, _player, records = fixture_data()
    handles = world(level)["GroupSaveDataMap"]["value"][0]["value"]["RawData"][
        "value"
    ]["individual_character_handle_ids"]
    handles[:] = [item for item in handles if item["instance_id"] != TWO]
    baseline = deepcopy(level)

    with pytest.raises(deletion.PalDeletionError, match="guild handle"):
        deletion.delete_owned_pals(level, records, TARGET, [ONE, TWO])

    assert level == baseline


def test_bulk_delete_rejects_duplicate_request_and_detects_remaining_reference():
    level, _player, records = fixture_data()

    with pytest.raises(ValueError, match="重複"):
        deletion.delete_owned_pals(level, records, TARGET, [ONE, ONE])
    with pytest.raises(deletion.PalDeletionError, match="参照が残っています"):
        deletion.assert_pal_references_absent(level, [ONE])


def test_session_tracks_only_authorized_removals_and_shifts_protected_indexes(
    monkeypatch,
):
    level, player, records = fixture_data()
    level_document = SimpleNamespace(
        gvas=SimpleNamespace(properties=level["properties"])
    )
    player_document = SimpleNamespace(
        gvas=SimpleNamespace(properties=player["properties"])
    )
    session = session_module.SaveSession(
        level_path=Path("Level.sav"),
        target_uid=TARGET,
        config=config.ToolConfig(),
        catalog=object(),
        level=level_document,
        player=player_document,
        records=records,
        opening_backup=None,
        server_status=safety.ServerProcessStatus(True),
        baseline_gvas_roundtrip_identical=True,
        baseline_snapshots={
            record.instance_id: {"fields": {"character_id": record.character_id}}
            for record in records
        },
    )
    # A non-target entry after both deleted entries must move left by two while
    # retaining its opening digest.  Use a synthetic protected key because the
    # fixture's three records are all editable.
    session.protected_entry_digests = {
        f"index:3:instance:{'F' * 32}": "D" * 64
    }
    # The synthetic key cannot be verified against the three-entry fixture;
    # exercise the shift helper independently, then run deletion with the real
    # empty protection set.
    assert session._shift_protected_entries_after_deletion({0, 1}) == {
        f"index:1:instance:{'F' * 32}": "D" * 64
    }
    session.protected_entry_digests = {}

    results = session.delete_pals([TWO, ONE])

    assert [item.instance_id for item in results] == [ONE, TWO]
    assert [record.instance_id for record in session.records] == [THREE]
    assert set(session.deleted_pals) == {ONE, TWO}
    session._verify_tracked_identity_changes()
    monkeypatch.setattr(
        session_module.SaveSession,
        "snapshots",
        lambda self: {THREE: self.baseline_snapshots[THREE]},
    )
    changes = session.changes()
    assert {item["pal_instance_id"] for item in changes} == {ONE, TWO}
    assert {item["operation"] for item in changes} == {"delete"}
