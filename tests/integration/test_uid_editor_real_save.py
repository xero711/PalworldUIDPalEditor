from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


codec = import_from("uid_pal_editor.codec")
catalog_module = import_from("uid_pal_editor.catalog")
config = import_from("uid_pal_editor.config")
identifiers = import_from("uid_pal_editor.identifiers")
editing = import_from("uid_pal_editor.editing")
deletion = import_from("uid_pal_editor.deletion")
maximization = import_from("uid_pal_editor.maximization")
passive_optimization = import_from("uid_pal_editor.passive_optimization")
pals = import_from("uid_pal_editor.pals")
properties = import_from("uid_pal_editor.properties")
session_module = import_from("uid_pal_editor.session")


@pytest.fixture(scope="module")
def real_level_sav() -> Path:
    configured = os.environ.get("PALWORLD_TEST_LEVEL_SAV")
    if not configured:
        pytest.skip(
            "set PALWORLD_TEST_LEVEL_SAV to opt in to the read-only Palworld 1.0 test"
        )
    path = Path(configured).expanduser().resolve()
    if not path.is_file():
        pytest.fail(f"PALWORLD_TEST_LEVEL_SAV is not a file: {path}")
    return path


@pytest.fixture(scope="module", autouse=True)
def real_test_uid():
    configured = os.environ.get("PALWORLD_TEST_UID")
    if not configured:
        pytest.skip(
            "set PALWORLD_TEST_UID to opt in to tests that inspect a real player"
        )
    try:
        normalized = identifiers.normalize_uid(configured)
    except ValueError as exception:
        pytest.fail(f"PALWORLD_TEST_UID is invalid: {exception}")
    previous = config.DEFAULT_TARGET_UID
    config.DEFAULT_TARGET_UID = f"UID{normalized}"
    try:
        yield
    finally:
        config.DEFAULT_TARGET_UID = previous


def _int64_last_used_times(gvas) -> list[int]:
    world_property = gvas.properties.get("worldSaveData")
    assert isinstance(world_property, dict), "worldSaveData property is absent"
    world = world_property.get("value")
    assert isinstance(world, dict), "worldSaveData is not a decoded struct"

    recover = world.get("LevelObjectRecoverPartySaveData")
    assert isinstance(recover, dict), "LevelObjectRecoverPartySaveData is absent"
    assert recover.get("type") == "MapProperty"

    values: list[int] = []
    int64_maps = 0
    for recover_entry in recover.get("value", []):
        if not isinstance(recover_entry, dict):
            continue
        recover_value = recover_entry.get("value")
        if not isinstance(recover_value, dict):
            continue
        last_used = recover_value.get("PlayerLastUsedTimes")
        if not isinstance(last_used, dict):
            continue
        assert last_used.get("type") == "MapProperty"
        assert last_used.get("value_type") == "Int64Property"
        int64_maps += 1
        for entry in last_used.get("value", []):
            if not isinstance(entry, dict):
                continue
            value = entry.get("value")
            assert isinstance(value, int) and not isinstance(value, bool)
            assert -(2**63) <= value <= 2**63 - 1
            values.append(value)

    assert int64_maps > 0, "PlayerLastUsedTimes Int64Property map was not decoded"
    # A live server may legitimately compact every entry from these maps.  The
    # value type itself must still decode as Int64Property and round-trip even
    # when all maps are currently empty.
    return values


def _copy_detected_appmanifest(source: Path, destination: Path) -> None:
    """Keep the isolated writer test behind the real build-ID safety gate."""

    build_id, manifest = catalog_module.detect_steam_server_build(source)
    assert build_id == "24181105"
    assert manifest is not None and manifest.is_file()
    shutil.copy2(manifest, destination / manifest.name)


def _read_stable_snapshot(source: Path, *, attempts: int = 8) -> bytes:
    """Read the same complete Level.sav twice without crossing an autosave."""

    for _ in range(attempts):
        before = source.stat()
        first = source.read_bytes()
        middle = source.stat()
        time.sleep(0.25)
        second = source.read_bytes()
        after = source.stat()
        if (
            before.st_size == middle.st_size == after.st_size
            and before.st_mtime_ns == middle.st_mtime_ns == after.st_mtime_ns
            and first == second
        ):
            return first
        time.sleep(0.5)
    pytest.fail("could not obtain a stable Level.sav snapshot between autosaves")


def test_palworld_1_0_plm_gvas_roundtrip_is_byte_identical_and_read_only(
    real_level_sav: Path, tmp_path: Path
):
    # Snapshot a possibly-live source once, then perform every operation on an
    # isolated file. A server autosave can no longer create a false failure,
    # while accidental writes by decode/serialize remain observable.
    source_snapshot = _read_stable_snapshot(real_level_sav)
    assert source_snapshot[8:11] == b"PlM", "expected a PLM/Oodle Level.sav"
    isolated = tmp_path / "Level.sav"
    isolated.write_bytes(source_snapshot)

    decoded = codec.decode_save(isolated)
    assert decoded.compressed_bytes == source_snapshot
    assert decoded.save_format == "PLM/Oodle"

    written_gvas = decoded.serialize_gvas()
    assert written_gvas == decoded.gvas_bytes

    recompressed = decoded.serialize_sav()
    reparsed = codec.validate_encoded_save(
        recompressed, custom_properties=decoded.custom_properties
    )
    decompressed_again, save_type_again = codec.decompress_sav_to_gvas(recompressed)
    assert save_type_again == decoded.save_type
    assert decompressed_again == decoded.gvas_bytes

    values_before = _int64_last_used_times(decoded.gvas)
    values_after = _int64_last_used_times(reparsed)
    assert values_after == values_before
    assert isolated.read_bytes() == source_snapshot


def test_palworld_1_0_json_edit_isolated_copy_reparses_and_protects_other_pals(
    real_level_sav: Path, tmp_path: Path
):
    """Exercise the full writer only on a disposable world-folder copy."""

    source_folder = real_level_sav.parent
    test_folder = tmp_path / "world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    (test_folder / "Level.sav").write_bytes(_read_stable_snapshot(real_level_sav))
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    if (source_folder / "Players").is_dir():
        shutil.copytree(source_folder / "Players", test_folder / "Players")

    session = session_module.SaveSession.open(
        test_folder / "Level.sav",
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    # Exercise the canonical constructor, not only the already-populated
    # layout.  The production world contains legitimate Pals where this
    # optional array is absent until the first work-rank edit.
    record = None
    before = None
    available_active: list[str] = []
    available_passives: list[str] = []
    for candidate in session.editable_records:
        if properties.WORK_SUITABILITY_PROPERTY in candidate.save_parameter:
            continue
        candidate_snapshot = editing.snapshot_pal(candidate)
        unavailable_active = {
            str(skill).rsplit("::", 1)[-1].casefold()
            for skill in (
                *candidate_snapshot["active_skills"],
                *candidate_snapshot["mastered_skills"],
            )
        }
        compatible_active = session.catalog.active_skill_ids_for_character(
            str(candidate_snapshot["character_id"])
        )
        available_active = [
            skill
            for skill in sorted(compatible_active, key=str.casefold)
            if skill.casefold() not in unavailable_active
        ]
        passive_identities = {
            str(skill).casefold() for skill in candidate_snapshot["passive_skills"]
        }
        compatible_passives = session.catalog.passive_skill_ids_for_character(
            str(candidate_snapshot["character_id"])
        )
        available_passives = [
            skill
            for skill in sorted(compatible_passives, key=str.casefold)
            if skill.casefold() not in passive_identities
        ]
        if available_active and available_passives:
            record = candidate
            before = candidate_snapshot
            break
    assert record is not None and before is not None
    assert properties.WORK_SUITABILITY_PROPERTY not in record.save_parameter
    new_level = 1 if before["level"] != 1 else 2

    active_before = list(before["active_skills"])
    mastered_before = list(before["mastered_skills"])
    new_active_asset = available_active[0]
    requested_active = active_before[:2] if len(active_before) >= 3 else active_before
    requested_active = [*requested_active, new_active_asset]
    expected_active = [
        value
        if "::" in value
        else f"EPalWazaID::{value}"
        for value in requested_active
    ]
    expected_new_active = f"EPalWazaID::{new_active_asset}"

    passive_before = list(before["passive_skills"])
    new_passive = available_passives[0]
    requested_passives = (
        [*passive_before[:3], new_passive]
        if len(passive_before) >= 4
        else [*passive_before, new_passive]
    )

    projected = dict(
        before,
        level=new_level,
        active_skills=expected_active,
        passive_skills=requested_passives,
    )
    desired_work_suitability = {
        work_type: 10 for work_type in properties.WORK_SUITABILITY_ORDER
    }
    projected_max_hp = editing.calculate_pal_derived_stats(
        projected, session.catalog
    )["max_hp"]
    assert isinstance(projected_max_hp, int)
    safe_hp = min(before["hp"], projected_max_hp)
    protected_before = dict(session.protected_entry_digests)

    result = session.import_payload(
        {
            "schema_version": 1,
            "target_player_uid": config.DEFAULT_TARGET_UID,
            "pals": [
                {
                    "pal_instance_id": before["pal_instance_id"],
                    "owner_uid": before["owner_uid"],
                    "container_id": before["container_id"],
                    "slot_index": before["slot_index"],
                    "level": new_level,
                    # Lowering level can lower the game-derived maximum HP.
                    # Supply a safe current HP in the same atomic Pal patch.
                    "hp": safe_hp,
                    "passive_skills": requested_passives,
                    "active_skills": requested_active,
                    "work_suitability": desired_work_suitability,
                }
            ],
        }
    )
    assert result.changed_count == 1
    staged_changes = session.changes()
    assert {change["pal_instance_id"] for change in staged_changes} == {
        before["pal_instance_id"]
    }
    expected_changed_fields = {
        "level",
        "exp",
        "passive_skills",
        "active_skills",
        "mastered_skills",
        "work_suitability",
    }
    if safe_hp != before["hp"]:
        expected_changed_fields.add("hp")
    assert expected_changed_fields <= {
        change["field"] for change in staged_changes
    }

    # The process check observes the host's live server, but the destination is
    # an isolated pytest temp folder. This flag is never used on the real save.
    saved = session.save(force_server_running=True)
    reparsed = session_module.SaveSession.open(
        saved,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    changed = next(
        item for item in reparsed.records if item.instance_id == before["instance_id"]
    )
    changed_snapshot = editing.snapshot_pal(changed)
    assert changed_snapshot["level"] == new_level
    assert changed_snapshot["hp"] == safe_hp
    assert changed_snapshot["passive_skills"] == requested_passives
    assert changed_snapshot["active_skills"] == expected_active
    assert changed_snapshot["work_suitability"] == desired_work_suitability
    assert expected_new_active in changed_snapshot["mastered_skills"]
    assert reparsed.protected_entry_digests == protected_before

    backups = list((test_folder / "tool_backups").iterdir())
    assert backups
    assert (backups[0] / "Level.sav").is_file()
    assert (backups[0] / "Players").is_dir()


def test_palworld_1_0_full_export_maximize_special_active_isolated_save_and_reopen(
    real_level_sav: Path, tmp_path: Path
):
    """Regress the WPF full-payload maximize/save path on an isolated world."""

    source_snapshot = _read_stable_snapshot(real_level_sav)
    source_folder = real_level_sav.parent
    test_folder = tmp_path / "maximize-special-active-world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    isolated_level = test_folder / "Level.sav"
    isolated_level.write_bytes(source_snapshot)
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    players_source = source_folder / "Players"
    assert players_source.is_dir(), "real maximize test requires Players"
    shutil.copytree(players_source, test_folder / "Players")

    session = session_module.SaveSession.open(
        isolated_level,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    exported = session.export_payload()
    exported_pals = exported["pals"]
    assert len(exported_pals) == len(session.records) > 0
    exported_by_id = {
        str(item["pal_instance_id"]).casefold(): item for item in exported_pals
    }

    def skill_identity(value: object) -> str:
        return str(value).rsplit("::", 1)[-1].casefold()

    def equipped_only_incompatible(snapshot: dict) -> list[str]:
        allowed = {
            skill_identity(skill)
            for skill in session.catalog.active_skill_ids_for_character(
                str(snapshot.get("character_id", ""))
            )
        }
        mastered = {
            skill_identity(skill) for skill in snapshot.get("mastered_skills", ())
        }
        return [
            str(skill)
            for skill in snapshot.get("active_skills", ())
            if skill_identity(skill) not in allowed
            and skill_identity(skill) not in mastered
        ]

    preferred_instance_id = os.environ.get("PALWORLD_TEST_INSTANCE_ID", "").strip()
    ordered_records = sorted(
        session.editable_records,
        key=lambda record: (
            record.instance_id.casefold() != preferred_instance_id.casefold(),
            record.instance_id.casefold(),
        ),
    )
    selected = None
    for record in ordered_records:
        before = exported_by_id.get(record.instance_id.casefold())
        if before is None:
            continue
        readonly_fields = set(before.get("readonly_fields", ()))
        if "*" in readonly_fields or readonly_fields.intersection(
            {"level", "hp", "awakening", "work_suitability", "mastered_skills"}
        ):
            continue
        special_active = equipped_only_incompatible(before)
        if not special_active:
            continue
        maximized_payload, summary = maximization.maximize_export_payload(
            exported,
            record.instance_id,
            config=session.config,
            catalog=session.catalog,
        )
        maximized_by_id = {
            str(item["pal_instance_id"]).casefold(): item
            for item in maximized_payload["pals"]
        }
        expected = maximized_by_id[record.instance_id.casefold()]
        if (
            {"hp", "work_suitability"}.intersection(summary.skipped_fields)
            or "hp" not in expected
            or "awakening" not in expected
            or not summary.changed_fields
        ):
            continue
        selected = (
            record,
            before,
            special_active,
            maximized_payload,
            expected,
            summary,
        )
        break
    if selected is None:
        pytest.skip(
            "real save has no editable Pal with an equipped-only incompatible "
            "active skill and fully writable maximize fields"
        )

    (
        target,
        target_before,
        special_active_before,
        maximized_payload,
        target_expected,
        maximize_summary,
    ) = selected
    assert maximize_summary.instance_id == target.instance_id
    assert target_expected["active_skills"] == target_before["active_skills"]
    assert target_expected["mastered_skills"][: len(target_before["mastered_skills"])] == (
        target_before["mastered_skills"]
    )
    for skill in special_active_before:
        identity = skill_identity(skill)
        assert sum(
            skill_identity(value) == identity
            for value in target_expected["mastered_skills"]
        ) == sum(
            skill_identity(value) == identity
            for value in target_before["mastered_skills"]
        )
    assert target_expected["awakening"] is True
    assert target_expected["work_suitability"] == {
        work_type: 10 for work_type in properties.WORK_SUITABILITY_ORDER
    }

    protected_before = dict(session.protected_entry_digests)
    other_entry_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in session.records
        if record.instance_id != target.instance_id
    }
    imported = session.import_payload(maximized_payload)
    expected_count = len(exported_pals)
    assert imported.processed_count == expected_count
    assert imported.matched_count == expected_count
    assert imported.applied_count == expected_count
    assert imported.skipped_count == 0
    assert imported.warnings == ()
    assert {
        result.instance_id for result in imported.results if result.changed
    } == {target.instance_id}

    staged_target = next(
        record for record in session.records if record.instance_id == target.instance_id
    )
    staged_snapshot = editing.snapshot_pal(staged_target, session.catalog)
    for field in ("level", "hp", "awakening", "work_suitability"):
        assert staged_snapshot[field] == target_expected[field]
    assert staged_snapshot["active_skills"] == target_before["active_skills"]

    # Process detection observes the host's server, but only the isolated
    # pytest directory is passed to save(). The real Level.sav remains a
    # read-only source for ``source_snapshot`` above.
    saved = session.save(force_server_running=True)
    assert saved.resolve() == isolated_level.resolve()
    assert saved.resolve() != real_level_sav.resolve()
    assert session.last_save_backup is not None
    assert (session.last_save_backup / "Level.sav").is_file()

    reopened = session_module.SaveSession.open(
        saved,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    reopened_target = next(
        record for record in reopened.records if record.instance_id == target.instance_id
    )
    reopened_snapshot = editing.snapshot_pal(reopened_target, reopened.catalog)
    for field in ("level", "hp", "awakening", "work_suitability"):
        assert reopened_snapshot[field] == target_expected[field]
    assert reopened_snapshot["active_skills"] == target_before["active_skills"]
    assert reopened_snapshot["mastered_skills"][: len(target_before["mastered_skills"])] == (
        target_before["mastered_skills"]
    )
    for skill in special_active_before:
        identity = skill_identity(skill)
        assert sum(
            skill_identity(value) == identity
            for value in reopened_snapshot["mastered_skills"]
        ) == sum(
            skill_identity(value) == identity
            for value in target_before["mastered_skills"]
        )
    reopened_other_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in reopened.records
        if record.instance_id in other_entry_digests
    }
    assert reopened_other_digests == other_entry_digests
    assert reopened.protected_entry_digests == protected_before


def test_palworld_1_0_attribute_combat_optimization_isolated_save_and_reopen(
    real_level_sav: Path, tmp_path: Path
):
    """Regress one-click combat passives through a real isolated full payload."""

    source_snapshot = _read_stable_snapshot(real_level_sav)
    source_folder = real_level_sav.parent
    test_folder = tmp_path / "combat-optimization-world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    isolated_level = test_folder / "Level.sav"
    isolated_level.write_bytes(source_snapshot)
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    players_source = source_folder / "Players"
    assert players_source.is_dir(), "real optimization test requires Players"
    shutil.copytree(players_source, test_folder / "Players")

    session = session_module.SaveSession.open(
        isolated_level,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    exported = session.export_payload()
    exported_by_id = {
        str(item["pal_instance_id"]).casefold(): item
        for item in exported["pals"]
    }
    selected = None
    ordered_records = sorted(
        session.editable_records,
        key=lambda record: (
            str(record.character_id).casefold() != "kabukiman",
            record.instance_id.casefold(),
        ),
    )
    for record in ordered_records:
        before = exported_by_id.get(record.instance_id.casefold())
        if before is None:
            continue
        readonly_fields = set(before.get("readonly_fields", ()))
        if "*" in readonly_fields or "passive_skills" in readonly_fields:
            continue
        metadata = session.catalog.character_data(str(before.get("character_id", "")))
        if not isinstance(metadata, dict) or not metadata.get("elements"):
            continue
        try:
            optimized_payload, summary = (
                passive_optimization.optimize_passives_export_payload(
                    exported,
                    record.instance_id,
                    profile="combat",
                    catalog=session.catalog,
                )
            )
        except ValueError:
            continue
        expected = next(
            item
            for item in optimized_payload["pals"]
            if str(item["pal_instance_id"]).casefold()
            == record.instance_id.casefold()
        )
        if expected["passive_skills"] == before["passive_skills"] and not summary.hp_adjusted:
            continue
        selected = record, before, optimized_payload, expected, summary
        break
    if selected is None:
        pytest.skip("real save has no writable attributed Pal needing combat optimization")

    target, target_before, optimized_payload, target_expected, summary = selected
    assert summary.instance_id == target.instance_id
    assert summary.profile == "combat"
    assert summary.passive_ids[:3] == (
        "PAL_ALLAttack_up3",
        "Noukin",
        "CoolTimeReduction_Up_1",
    )
    assert len(summary.passive_ids) == len(set(summary.passive_ids)) == 4
    assert summary.detected_elements
    assert target_expected["passive_skills"] == list(summary.passive_ids)
    if "hp" in target_expected:
        assert isinstance(summary.derived_max_hp, int)
        assert target_expected["hp"] <= summary.derived_max_hp
    assert summary.effect_totals["ShotAttack"] == 70.0
    assert summary.effect_totals["ActiveSkillCoolTime_Decrease"] == 30.0

    protected_before = dict(session.protected_entry_digests)
    other_entry_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in session.records
        if record.instance_id != target.instance_id
    }
    imported = session.import_payload(optimized_payload)
    assert imported.processed_count == len(exported["pals"])
    assert imported.matched_count == len(exported["pals"])
    assert imported.applied_count == len(exported["pals"])
    assert imported.skipped_count == 0
    assert imported.warnings == ()
    assert {
        result.instance_id for result in imported.results if result.changed
    } == {target.instance_id}

    staged_target = next(
        record for record in session.records if record.instance_id == target.instance_id
    )
    staged_snapshot = editing.snapshot_pal(staged_target, session.catalog)
    assert staged_snapshot["passive_skills"] == list(summary.passive_ids)
    if "hp" in target_expected:
        assert staged_snapshot["hp"] == target_expected["hp"]

    saved = session.save(force_server_running=True)
    assert saved.resolve() == isolated_level.resolve()
    assert saved.resolve() != real_level_sav.resolve()
    assert session.last_save_backup is not None
    assert (session.last_save_backup / "Level.sav").is_file()

    reopened = session_module.SaveSession.open(
        saved,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    reopened_target = next(
        record for record in reopened.records if record.instance_id == target.instance_id
    )
    reopened_snapshot = editing.snapshot_pal(reopened_target, reopened.catalog)
    assert reopened_snapshot["passive_skills"] == list(summary.passive_ids)
    if "hp" in target_expected:
        assert reopened_snapshot["hp"] == target_expected["hp"]
    reopened_other_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in reopened.records
        if record.instance_id in other_entry_digests
    }
    assert reopened_other_digests == other_entry_digests
    assert reopened.protected_entry_digests == protected_before
    assert target_before != target_expected


def test_palworld_1_0_duplicate_pal_isolated_save_and_reopen(
    real_level_sav: Path, tmp_path: Path
):
    """Bulk-duplicate real Pals only inside a disposable complete world copy."""

    source_snapshot = _read_stable_snapshot(real_level_sav)
    source_folder = real_level_sav.parent
    test_folder = tmp_path / "duplicate-world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    (test_folder / "Level.sav").write_bytes(source_snapshot)
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    players_source = source_folder / "Players"
    assert players_source.is_dir(), "real duplication test requires Players"
    shutil.copytree(players_source, test_folder / "Players")

    session = session_module.SaveSession.open(
        test_folder / "Level.sav",
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    initial_record_count = len(session.records)
    assert initial_record_count > 0
    assert session.player is not None
    assert session.editable_records
    source = session.editable_records[0]
    source_before = session._snapshot_record(source)
    source_entry_before = session_module.semantic_digest(source.entry)
    existing_ids = {record.instance_id for record in session.records}
    protected_before = dict(session.protected_entry_digests)

    pal_box_id = pals.get_player_container_ids(
        session.player.gvas
    ).pal_box_container_id
    assert pal_box_id is not None
    box_entries = [
        entry
        for entry in session.world["CharacterContainerSaveData"]["value"]
        if identifiers.try_normalize_uid(entry.get("key", {}).get("ID"))
        == pal_box_id
    ]
    assert len(box_entries) == 1
    box_value = box_entries[0]["value"]
    capacity = properties.property_scalar(box_value["SlotNum"])
    slots = box_value["Slots"]["value"]["values"]
    used_slots = {
        properties.property_scalar(slot.get("SlotIndex")) for slot in slots
    }
    expected_slots = [
        index for index in range(capacity) if index not in used_slots
    ][:2]
    assert len(expected_slots) == 2, "real bulk-duplication test requires two free PalBox slots"
    duplication_capacity = session.export_payload()["duplication_capacity"]
    assert duplication_capacity["available"] is True
    assert duplication_capacity["available_slots"] == capacity - len(used_slots)
    assert duplication_capacity["effective_maximum"] == min(
        capacity - len(used_slots),
        session.config.max_duplicate_count,
    )

    duplicated = session.duplicate_pals(source.instance_id, 2)

    assert len(session.records) == initial_record_count + 2
    assert len(duplicated) == 2
    assert len({item.new_instance_id for item in duplicated}) == 2
    for index, item in enumerate(duplicated):
        assert item.source_instance_id == source.instance_id
        assert item.new_instance_id not in existing_ids
        assert item.target_container_id == pal_box_id
        assert item.slot_index == expected_slots[index]
    original_after = next(
        record for record in session.records if record.instance_id == source.instance_id
    )
    assert session._snapshot_record(original_after) == source_before
    assert session_module.semantic_digest(original_after.entry) == source_entry_before
    created_before_save = {
        item.new_instance_id: session._snapshot_record(next(
            record
            for record in session.records
            if record.instance_id == item.new_instance_id
        ))
        for item in duplicated
    }
    additions = [
        change for change in session.changes() if change.get("operation") == "add"
    ]
    assert len(additions) == 2
    additions_by_id = {item["pal_instance_id"]: item for item in additions}
    for index, item in enumerate(duplicated):
        addition = additions_by_id[item.new_instance_id]
        assert addition["field"] == "パル複製（新規）"
        assert addition["before"] is None
        assert addition["after"]["source_instance_id"] == source.instance_id
        assert addition["after"]["slot_index"] == expected_slots[index]
        assert addition["after"]["level"] == created_before_save[item.new_instance_id]["level"]

    # Process detection observes the host's server, but this path is an
    # isolated pytest directory. The real source is never passed to save().
    saved = session.save(force_server_running=True)
    reopened = session_module.SaveSession.open(
        saved,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )

    assert len(reopened.records) == initial_record_count + 2
    reopened_source = next(
        record for record in reopened.records if record.instance_id == source.instance_id
    )
    assert reopened._snapshot_record(reopened_source) == source_before
    assert session_module.semantic_digest(reopened_source.entry) == source_entry_before
    for item in duplicated:
        reopened_created = next(
            record
            for record in reopened.records
            if record.instance_id == item.new_instance_id
        )
        assert reopened._snapshot_record(reopened_created) == created_before_save[item.new_instance_id]
    assert reopened.protected_entry_digests == protected_before
    assert saved.resolve() == (test_folder / "Level.sav").resolve()
    assert saved.resolve() != real_level_sav.resolve()


def test_palworld_1_0_saved_level_and_passives_are_used_by_later_duplicate(
    real_level_sav: Path, tmp_path: Path
):
    """Regress the WPF sequence: edit, save, reopen, then duplicate."""

    source_folder = real_level_sav.parent
    test_folder = tmp_path / "edit-then-duplicate-world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    (test_folder / "Level.sav").write_bytes(_read_stable_snapshot(real_level_sav))
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    shutil.copytree(source_folder / "Players", test_folder / "Players")

    session = session_module.SaveSession.open(
        test_folder / "Level.sav",
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    assert session.export_payload()["duplication_capacity"]["available_slots"] >= 1
    requested_passives = [
        "CraftSpeed_up2",
        "PAL_CorporateSlave",
        "Nocturnal",
        "CraftSpeed_up1",
    ]
    assert all(session.catalog.is_known_passive(item) for item in requested_passives)
    source = next(
        record
        for record in session.editable_records
        if isinstance(record.level, int)
        and record.level < session.catalog.max_level
    )
    before = editing.snapshot_pal(source, session.catalog)
    new_level = before["level"] + 1
    projected = dict(
        before,
        level=new_level,
        passive_skills=requested_passives,
    )
    projected_max_hp = editing.calculate_pal_derived_stats(
        projected,
        session.catalog,
    )["max_hp"]
    assert isinstance(projected_max_hp, int)
    safe_hp = min(before["hp"], projected_max_hp)
    imported = session.import_payload(
        {
            "schema_version": 1,
            "target_player_uid": config.DEFAULT_TARGET_UID,
            "pals": [
                {
                    "pal_instance_id": source.instance_id,
                    "owner_uid": source.owner_uid,
                    "container_id": source.container_id,
                    "slot_index": source.slot_index,
                    "level": new_level,
                    # A complete WPF snapshot includes the untouched old EXP;
                    # the backend must synchronize it to the new level.
                    "exp": before["exp"],
                    "hp": safe_hp,
                    "passive_skills": requested_passives,
                }
            ],
        }
    )
    assert imported.changed_count == 1
    assert imported.skipped_count == 0
    edited_path = session.save(force_server_running=True)

    edited = session_module.SaveSession.open(
        edited_path,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    edited_source = next(
        record for record in edited.records if record.instance_id == source.instance_id
    )
    edited_snapshot = editing.snapshot_pal(edited_source, edited.catalog)
    assert edited_snapshot["level"] == new_level
    assert edited_snapshot["passive_skills"] == requested_passives
    assert edited_snapshot["exp"] == edited.catalog.pal_total_exp(new_level)

    duplicated = edited.duplicate_pal(source.instance_id)
    staged_clone = next(
        record for record in edited.records if record.instance_id == duplicated.new_instance_id
    )
    staged_snapshot = editing.snapshot_pal(staged_clone, edited.catalog)
    for field in ("character_id", "level", "exp", "hp", "passive_skills"):
        assert staged_snapshot[field] == edited_snapshot[field]
    duplicated_path = edited.save(force_server_running=True)

    reopened = session_module.SaveSession.open(
        duplicated_path,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    reopened_source = next(
        record for record in reopened.records if record.instance_id == source.instance_id
    )
    reopened_clone = next(
        record
        for record in reopened.records
        if record.instance_id == duplicated.new_instance_id
    )
    source_snapshot = editing.snapshot_pal(reopened_source, reopened.catalog)
    clone_snapshot = editing.snapshot_pal(reopened_clone, reopened.catalog)
    for field in ("character_id", "level", "exp", "hp", "passive_skills"):
        assert clone_snapshot[field] == source_snapshot[field]


def test_palworld_1_0_bulk_delete_isolated_save_removes_only_selected_refs(
    real_level_sav: Path, tmp_path: Path
):
    """Delete two real Pals only inside a disposable complete world copy."""

    source_snapshot = _read_stable_snapshot(real_level_sav)
    source_folder = real_level_sav.parent
    test_folder = tmp_path / "delete-world"
    test_folder.mkdir()
    _copy_detected_appmanifest(real_level_sav, tmp_path)
    (test_folder / "Level.sav").write_bytes(source_snapshot)
    for name in ("LevelMeta.sav", "WorldOption.sav"):
        candidate = source_folder / name
        if candidate.is_file():
            shutil.copy2(candidate, test_folder / name)
    players_source = source_folder / "Players"
    assert players_source.is_dir(), "real deletion test requires Players"
    shutil.copytree(players_source, test_folder / "Players")

    player_hashes_before = {
        path.relative_to(test_folder / "Players").as_posix(): codec.sha256_bytes(
            path.read_bytes()
        )
        for path in (test_folder / "Players").rglob("*")
        if path.is_file()
    }
    session = session_module.SaveSession.open(
        test_folder / "Level.sav",
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )
    selected = []
    for record in session.editable_records:
        counts = deletion.pal_reference_counts(
            session.level.gvas, [record.instance_id]
        )[record.instance_id]
        if counts == {"character": 1, "container_slot": 1, "group_handle": 1}:
            selected.append(record)
        if len(selected) == 2:
            break
    assert len(selected) == 2, "real deletion test requires two unambiguous Pals"
    selected_ids = [record.instance_id for record in selected]
    before_counts = deletion.pal_reference_counts(session.level.gvas, selected_ids)
    assert all(
        counts == {"character": 1, "container_slot": 1, "group_handle": 1}
        for counts in before_counts.values()
    )
    retained_entry_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in session.records
        if record.instance_id not in set(selected_ids)
    }
    protected_digest_values = sorted(session.protected_entry_digests.values())

    results = session.delete_pals(selected_ids)

    assert {result.instance_id for result in results} == set(selected_ids)
    assert deletion.pal_reference_counts(session.level.gvas, selected_ids) == {
        instance_id: {
            "character": 0,
            "container_slot": 0,
            "group_handle": 0,
        }
        for instance_id in selected_ids
    }
    changes = session.changes()
    delete_changes = [item for item in changes if item.get("operation") == "delete"]
    assert {item["pal_instance_id"] for item in delete_changes} == set(selected_ids)

    # Process detection observes the host's server, but only this isolated
    # pytest directory is passed to save().
    saved = session.save(force_server_running=True)
    assert session.last_save_backup is not None
    assert (session.last_save_backup / "Level.sav").is_file()
    reopened = session_module.SaveSession.open(
        saved,
        config.DEFAULT_TARGET_UID,
        backup_before_open=False,
    )

    deletion.assert_pal_references_absent(reopened.level.gvas, selected_ids)
    assert not set(selected_ids) & {record.instance_id for record in reopened.records}
    reopened_digests = {
        record.instance_id: session_module.semantic_digest(record.entry)
        for record in reopened.records
        if record.instance_id in retained_entry_digests
    }
    assert reopened_digests == retained_entry_digests
    assert sorted(reopened.protected_entry_digests.values()) == protected_digest_values
    player_hashes_after = {
        path.relative_to(test_folder / "Players").as_posix(): codec.sha256_bytes(
            path.read_bytes()
        )
        for path in (test_folder / "Players").rglob("*")
        if path.is_file()
    }
    assert player_hashes_after == player_hashes_before
    assert saved.resolve() == (test_folder / "Level.sav").resolve()
    assert saved.read_bytes() != source_snapshot
