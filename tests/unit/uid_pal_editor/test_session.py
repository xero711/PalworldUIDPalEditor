from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.dynamic_importer import import_from


config = import_from("uid_pal_editor.config")
safety = import_from("uid_pal_editor.safety")
session_module = import_from("uid_pal_editor.session")


def _minimal_session(*, baseline_identical: bool):
    return session_module.SaveSession(
        level_path=Path("Level.sav"),
        target_uid=config.DEFAULT_TARGET_UID.removeprefix("UID"),
        config=config.ToolConfig(),
        catalog=object(),
        level=object(),
        player=None,
        records=[],
        opening_backup=None,
        server_status=safety.ServerProcessStatus(True),
        baseline_gvas_roundtrip_identical=baseline_identical,
    )


def test_save_refuses_non_byte_identical_unmodified_baseline(monkeypatch):
    session = _minimal_session(baseline_identical=False)
    monkeypatch.setattr(
        session_module.SaveSession,
        "changes",
        lambda self: [{"field": "level", "before": 1, "after": 2}],
    )

    with pytest.raises(session_module.SaveVerificationError, match="閲覧専用"):
        session.save()


def test_save_refuses_catalog_or_server_build_mismatch(monkeypatch):
    session = _minimal_session(baseline_identical=True)
    session.catalog_audit = SimpleNamespace(ok=False, errors=("build mismatch",))
    monkeypatch.setattr(
        session_module.SaveSession,
        "changes",
        lambda self: [{"field": "level", "before": 1, "after": 2}],
    )

    with pytest.raises(session_module.SaveVerificationError, match="カタログ"):
        session.save()


def test_save_fails_closed_when_catalog_audit_is_unavailable(monkeypatch):
    session = _minimal_session(baseline_identical=True)
    session.catalog_audit = None
    monkeypatch.setattr(
        session_module.SaveSession,
        "changes",
        lambda self: [{"field": "level", "before": 1, "after": 2}],
    )

    with pytest.raises(session_module.SaveVerificationError, match="利用"):
        session.save()


def test_save_refreshes_catalog_audit_and_rejects_new_mismatch(monkeypatch):
    session = _minimal_session(baseline_identical=True)
    session.catalog_audit = SimpleNamespace(ok=True, errors=())
    refreshed = SimpleNamespace(ok=False, errors=("server updated after open",))
    session.catalog = SimpleNamespace(audit=lambda _path: refreshed)
    monkeypatch.setattr(
        session_module.SaveSession,
        "changes",
        lambda self: [{"field": "level", "before": 1, "after": 2}],
    )

    with pytest.raises(session_module.SaveVerificationError, match="server updated"):
        session.save()
    assert session.catalog_audit is refreshed


def test_editable_records_require_explicit_target_owner():
    session = _minimal_session(baseline_identical=True)
    target = session.target_uid
    session.records = [
        SimpleNamespace(readonly=False, owner_uid=target),
        SimpleNamespace(readonly=False, owner_uid=None),
        SimpleNamespace(readonly=False, owner_uid="F" * 32),
        SimpleNamespace(readonly=True, owner_uid=target),
    ]

    assert session.editable_records == [session.records[0]]


def test_palworld_1_0_field_scanner_finds_player_mutation_count_without_mutation():
    decoded = SimpleNamespace(
        gvas=SimpleNamespace(
            properties={
                "SaveData": {
                    "value": {
                        "RecordData": {
                            "value": {
                                "MutationCount": {
                                    "id": None,
                                    "type": "IntProperty",
                                    "value": 1,
                                }
                            }
                        }
                    }
                }
            }
        )
    )
    session = _minimal_session(baseline_identical=True)
    session.player = decoded

    result = session.player_palworld_1_0_fields()

    assert result == [
        {
            "path": ".player.SaveData.value.RecordData.value.MutationCount",
            "field": "MutationCount",
            "property_type": "IntProperty",
            "value": 1,
        }
    ]


def test_changes_reports_tracked_duplicate_as_japanese_addition(monkeypatch):
    source_id = "A" * 32
    new_id = "B" * 32
    session = _minimal_session(baseline_identical=True)
    session.records = [SimpleNamespace(instance_id=new_id)]
    session.baseline_snapshots = {}
    session.duplicated_pals[new_id] = SimpleNamespace(
        source_instance_id=source_id
    )
    monkeypatch.setattr(
        session_module.SaveSession,
        "_snapshot_record",
        lambda self, record, **_options: {
            "instance_id": record.instance_id,
            "character_id": "SheepBall",
            "location": "PalBox",
            "container_id": "C" * 32,
            "slot_index": 7,
        },
    )

    assert session.changes() == [
        {
            "operation": "add",
            "pal_instance_id": new_id,
            "character_id": "SheepBall",
            "field": "パル複製（新規）",
            "before": None,
            "after": {
                "instance_id": new_id,
                "character_id": "SheepBall",
                "location": "PalBox",
                "container_id": "C" * 32,
                "slot_index": 7,
                "source_instance_id": source_id,
            },
        }
    ]


def test_fast_snapshot_can_omit_large_derived_catalog_metadata(monkeypatch):
    editing = import_from("uid_pal_editor.editing")
    session = _minimal_session(baseline_identical=False)
    session.catalog = object()
    record = SimpleNamespace(instance_id="A" * 32)
    monkeypatch.setattr(
        editing,
        "snapshot_pal",
        lambda candidate, catalog: {
            "instance_id": candidate.instance_id,
            "level": 80,
            "readonly_metadata": {"raw_field_types": {"Level": "ByteProperty"}},
        },
    )

    snapshot = session._snapshot_record(
        record,
        include_catalog_metadata=False,
    )

    assert snapshot["instance_id"] == "A" * 32
    assert snapshot["level"] == 80
    assert "catalog_metadata" not in snapshot


def test_fast_read_only_open_skips_every_write_safety_cost_and_fails_closed(
    monkeypatch, tmp_path
):
    uid = "A" * 32
    level_path = tmp_path / "Level.sav"
    player_path = tmp_path / "Players" / f"{uid}.sav"
    player_path.parent.mkdir()
    level_path.write_bytes(b"level")
    player_path.write_bytes(b"player")

    class FakeDecoded:
        save_format = "PLM/Oodle"
        compressed_size = 10
        decompressed_size = 100
        source_sha256 = "B" * 64
        gvas = SimpleNamespace(properties={})

        def gvas_roundtrip_is_identical(self):
            raise AssertionError("高速表示でGVAS再シリアライズしてはいけません")

    catalog = SimpleNamespace(
        catalog_id="test-catalog",
        palworld_version="1.0",
        counts={"characters": 1, "passives": 1, "active_skills": 1},
        audit=lambda _path: (_ for _ in ()).throw(
            AssertionError("高速表示でカタログ監査してはいけません")
        ),
    )
    monkeypatch.setattr(
        session_module,
        "detect_palserver_processes",
        lambda: safety.ServerProcessStatus(True),
    )
    monkeypatch.setattr(session_module, "decode_save", lambda _path: FakeDecoded())
    monkeypatch.setattr(session_module, "extract_owned_pals", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        session_module,
        "create_backup",
        lambda _path: (_ for _ in ()).throw(
            AssertionError("高速表示でバックアップを作成してはいけません")
        ),
    )
    monkeypatch.setattr(
        session_module,
        "semantic_digest",
        lambda _value: (_ for _ in ()).throw(
            AssertionError("高速表示で保護ハッシュを計算してはいけません")
        ),
    )
    monkeypatch.setattr(
        session_module.SaveSession,
        "capture_baseline",
        lambda _self: (_ for _ in ()).throw(
            AssertionError("高速表示で基準スナップショットを作ってはいけません")
        ),
    )

    opened = session_module.SaveSession.open(
        level_path,
        uid,
        catalog=catalog,
        backup_before_open=False,
        fast_read_only=True,
    )

    assert opened.opening_backup is None
    assert opened.catalog_audit is None
    assert opened.baseline_gvas_roundtrip_identical is False
    assert opened.baseline_snapshots == {}
    assert opened.protected_entry_digests == {}
    with pytest.raises(session_module.SessionError, match="変更がありません"):
        opened.save()


def test_duplicate_pal_stages_graph_and_logs_unsaved_copy(monkeypatch):
    source_id = "A" * 32
    new_id = "B" * 32
    container_id = "C" * 32
    original_gvas = {"graph": "original"}
    staged_gvas = {"graph": "staged"}
    source_record = SimpleNamespace(instance_id=source_id)
    created_record = SimpleNamespace(
        instance_id=new_id,
        readonly=False,
        owner_uid=config.DEFAULT_TARGET_UID.removeprefix("UID"),
        location="PalBox",
        container_id=container_id,
        slot_index=9,
    )
    result = SimpleNamespace(
        source_instance_id=source_id,
        new_instance_id=new_id,
        target_container_id=container_id,
        slot_index=9,
        group_id="D" * 32,
        record=created_record,
    )
    logs = []
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas=original_gvas)
    session.player = SimpleNamespace(gvas={"player": True})
    session.records = [source_record]
    session.log_callback = logs.append

    codec = import_from("uid_pal_editor.codec")
    monkeypatch.setattr(codec, "clone_gvas", lambda value: staged_gvas)
    monkeypatch.setattr(session_module, "pal_box_free_slot_count", lambda *_args: 10)

    def fake_extract(gvas, player, target, **kwargs):
        assert gvas is staged_gvas
        return [source_record, created_record] if gvas.get("duplicated") else [source_record]

    def fake_duplicate(gvas, player, records, target, requested, *, uuid_factory):
        assert gvas is staged_gvas
        assert records == [source_record]
        assert requested == source_id
        assert uuid_factory() == new_id
        gvas["duplicated"] = True
        return result

    monkeypatch.setattr(session_module, "extract_owned_pals", fake_extract)
    monkeypatch.setattr(session_module, "duplicate_owned_pal", fake_duplicate)

    actual = session.duplicate_pal(source_id, new_instance_id=new_id)

    assert actual is result
    assert session.level.gvas is staged_gvas
    assert session.records == [source_record, created_record]
    assert session.duplicated_pals == {new_id: result}
    assert any("パルをパルボックスへ複製しました（未保存）" in item for item in logs)
    assert any(f"新規={new_id}" in item for item in logs)


def test_duplicate_pal_does_not_commit_failed_postcondition(monkeypatch):
    source_id = "A" * 32
    new_id = "B" * 32
    container_id = "C" * 32
    original_gvas = {"graph": "original"}
    staged_gvas = {"graph": "staged"}
    source_record = SimpleNamespace(instance_id=source_id)
    wrong_owner = SimpleNamespace(
        instance_id=new_id,
        readonly=False,
        owner_uid="F" * 32,
        location="PalBox",
        container_id=container_id,
        slot_index=9,
    )
    result = SimpleNamespace(
        source_instance_id=source_id,
        new_instance_id=new_id,
        target_container_id=container_id,
        slot_index=9,
        record=wrong_owner,
    )
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas=original_gvas)
    session.player = SimpleNamespace(gvas={"player": True})
    session.records = [source_record]

    codec = import_from("uid_pal_editor.codec")
    monkeypatch.setattr(codec, "clone_gvas", lambda value: staged_gvas)
    monkeypatch.setattr(session_module, "pal_box_free_slot_count", lambda *_args: 10)
    monkeypatch.setattr(
        session_module,
        "extract_owned_pals",
        lambda gvas, player, target, **kwargs: (
            [source_record, wrong_owner]
            if gvas.get("duplicated")
            else [source_record]
        ),
    )

    def fake_duplicate(gvas, *args, **kwargs):
        gvas["duplicated"] = True
        return result

    monkeypatch.setattr(session_module, "duplicate_owned_pal", fake_duplicate)

    with pytest.raises(session_module.SaveVerificationError, match="所有者"):
        session.duplicate_pal(source_id)

    assert session.level.gvas is original_gvas
    assert session.records == [source_record]
    assert session.duplicated_pals == {}


def test_duplicate_pals_commits_all_copies_after_one_staging_clone(monkeypatch):
    source_id = "A" * 32
    planned_ids = ["B" * 32, "C" * 32, "D" * 32]
    container_id = "E" * 32
    original_gvas = {"graph": "original"}
    staged_gvas = {"graph": "staged", "created": []}
    source_record = SimpleNamespace(instance_id=source_id)
    created_records = [
        SimpleNamespace(
            instance_id=value,
            readonly=False,
            owner_uid=config.DEFAULT_TARGET_UID.removeprefix("UID"),
            location="PalBox",
            container_id=container_id,
            slot_index=index + 2,
        )
        for index, value in enumerate(planned_ids)
    ]
    results = [
        SimpleNamespace(
            source_instance_id=source_id,
            new_instance_id=value,
            target_container_id=container_id,
            slot_index=index + 2,
            group_id="F" * 32,
            record=created_records[index],
        )
        for index, value in enumerate(planned_ids)
    ]
    clone_count = 0
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas=original_gvas)
    session.player = SimpleNamespace(gvas={"player": True})
    session.records = [source_record]
    session.log_callback = lambda _message: (_ for _ in ()).throw(
        RuntimeError("ログ表示だけ失敗")
    )

    codec = import_from("uid_pal_editor.codec")

    def fake_clone(value):
        nonlocal clone_count
        assert value is original_gvas
        clone_count += 1
        return staged_gvas

    monkeypatch.setattr(codec, "clone_gvas", fake_clone)
    monkeypatch.setattr(session_module, "pal_box_free_slot_count", lambda *_args: 10)

    def fake_extract(gvas, player, target, **kwargs):
        assert gvas is staged_gvas
        return [source_record] + created_records[: len(gvas["created"])]

    def fake_duplicate(gvas, player, records, target, requested, *, uuid_factory):
        index = len(gvas["created"])
        assert requested == source_id
        assert uuid_factory() == planned_ids[index]
        assert records == [source_record] + created_records[:index]
        gvas["created"].append(planned_ids[index])
        return results[index]

    monkeypatch.setattr(session_module, "extract_owned_pals", fake_extract)
    monkeypatch.setattr(session_module, "duplicate_owned_pal", fake_duplicate)

    actual = session.duplicate_pals(
        source_id,
        3,
        new_instance_ids=planned_ids,
    )

    assert actual == results
    assert clone_count == 1
    assert session.level.gvas is staged_gvas
    assert session.records == [source_record, *created_records]
    assert list(session.duplicated_pals) == planned_ids


def test_duplicate_pals_discards_entire_batch_when_later_copy_fails(monkeypatch):
    source_id = "A" * 32
    planned_ids = ["B" * 32, "C" * 32, "D" * 32]
    original_gvas = {"graph": "original"}
    staged_gvas = {"graph": "staged", "created": []}
    source_record = SimpleNamespace(instance_id=source_id)
    existing_result = SimpleNamespace(source_instance_id="0" * 32)
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas=original_gvas)
    session.player = SimpleNamespace(gvas={"player": True})
    session.records = [source_record]
    session.duplicated_pals["9" * 32] = existing_result

    codec = import_from("uid_pal_editor.codec")
    monkeypatch.setattr(codec, "clone_gvas", lambda value: staged_gvas)
    monkeypatch.setattr(session_module, "pal_box_free_slot_count", lambda *_args: 10)
    monkeypatch.setattr(
        session_module,
        "extract_owned_pals",
        lambda gvas, player, target, **kwargs: [source_record],
    )

    def fail_second(gvas, player, records, target, requested, *, uuid_factory):
        generated = uuid_factory()
        if len(gvas["created"]) == 1:
            raise RuntimeError("2件目の注入失敗")
        gvas["created"].append(generated)
        return SimpleNamespace(new_instance_id=generated, record=source_record)

    monkeypatch.setattr(session_module, "duplicate_owned_pal", fail_second)

    with pytest.raises(RuntimeError, match="2件目"):
        session.duplicate_pals(source_id, 3, new_instance_ids=planned_ids)

    assert session.level.gvas is original_gvas
    assert session.records == [source_record]
    assert session.duplicated_pals == {"9" * 32: existing_result}


@pytest.mark.parametrize("count", [0, -1, 101, True, 1.5])
def test_duplicate_pals_rejects_invalid_count_without_cloning(monkeypatch, count):
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas={"graph": "original"})
    codec = import_from("uid_pal_editor.codec")
    monkeypatch.setattr(
        codec,
        "clone_gvas",
        lambda value: (_ for _ in ()).throw(AssertionError("must not clone")),
    )

    with pytest.raises(ValueError, match="複製数"):
        session.duplicate_pals("A" * 32, count)


def test_duplicate_pals_rejects_duplicate_or_mismatched_planned_ids():
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas={"graph": "original"})

    with pytest.raises(ValueError, match="件数"):
        session.duplicate_pals("A" * 32, 2, new_instance_ids=["B" * 32])
    with pytest.raises(ValueError, match="重複"):
        session.duplicate_pals(
            "A" * 32,
            2,
            new_instance_ids=["B" * 32, "B" * 32],
        )


def test_duplicate_pals_rejects_insufficient_capacity_before_cloning(monkeypatch):
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(gvas={"graph": "original"})
    session.player = SimpleNamespace(gvas={"player": True})
    monkeypatch.setattr(session_module, "pal_box_free_slot_count", lambda *_args: 1)
    codec = import_from("uid_pal_editor.codec")
    monkeypatch.setattr(
        codec,
        "clone_gvas",
        lambda value: (_ for _ in ()).throw(AssertionError("must not clone")),
    )

    with pytest.raises(session_module.PalBoxFullError, match="要求=2体、空き=1枠"):
        session.duplicate_pals("A" * 32, 2)


def test_save_rejects_untracked_added_pal_before_writing():
    session = _minimal_session(baseline_identical=True)
    session.records = [SimpleNamespace(instance_id="B" * 32)]
    session.baseline_snapshots = {}

    with pytest.raises(session_module.SaveVerificationError, match="追跡されていない"):
        session.save()


def test_save_rejects_untracked_removed_pal_before_writing():
    session = _minimal_session(baseline_identical=True)
    session.records = []
    session.baseline_snapshots = {"A" * 32: {"level": 1}}

    with pytest.raises(session_module.SaveVerificationError, match="パルが消えている"):
        session.save()


def test_import_payload_rejects_json_from_a_different_source_save():
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(source_sha256="A" * 64)

    with pytest.raises(session_module.SourceChangedError, match="別のワールド"):
        session.import_payload(
            {
                "schema_version": 1,
                "target_player_uid": session.target_uid,
                "source": {"source_sha256": "B" * 64},
                "pals": [],
            }
        )


@pytest.mark.parametrize(
    "source",
    ["not-a-hash", 123, {"unexpected": "object"}],
)
def test_import_payload_rejects_malformed_source_hash(source):
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(source_sha256="A" * 64)

    with pytest.raises(session_module.SessionError, match="source_sha256"):
        session.import_payload(
            {
                "schema_version": 1,
                "target_player_uid": session.target_uid,
                "source": {"source_sha256": source},
                "pals": [],
            }
        )


def test_import_payload_rejects_json_from_a_different_player_save():
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(source_sha256="A" * 64)
    session.player = SimpleNamespace(source_sha256="B" * 64)

    with pytest.raises(session_module.SourceChangedError):
        session.import_payload(
            {
                "schema_version": 1,
                "target_player_uid": session.target_uid,
                "source": {
                    "source_sha256": "A" * 64,
                    "player_sha256": "C" * 64,
                },
                "pals": [],
            }
        )


@pytest.mark.parametrize("player_hash", ["not-a-hash", 123, {"bad": "shape"}])
def test_import_payload_rejects_malformed_player_hash(player_hash):
    session = _minimal_session(baseline_identical=True)
    session.level = SimpleNamespace(source_sha256="A" * 64)

    with pytest.raises(session_module.SessionError, match="player_sha256"):
        session.import_payload(
            {
                "schema_version": 1,
                "target_player_uid": session.target_uid,
                "source": {
                    "source_sha256": "A" * 64,
                    "player_sha256": player_hash,
                },
                "pals": [],
            }
        )


def test_player_source_verification_detects_changed_file(tmp_path: Path):
    save_folder = tmp_path / "World"
    player_path = save_folder / "Players" / f"{config.DEFAULT_TARGET_UID.removeprefix('UID')}.sav"
    player_path.parent.mkdir(parents=True)
    player_path.write_bytes(b"original-player")
    session = _minimal_session(baseline_identical=True)
    session.level_path = save_folder / "Level.sav"
    session.player = SimpleNamespace(
        source_sha256=session_module.sha256_bytes(b"original-player")
    )

    session._verify_player_source()
    player_path.write_bytes(b"changed-player")

    with pytest.raises(session_module.SourceChangedError):
        session._verify_player_source()


def test_player_source_verification_detects_newly_created_file(tmp_path: Path):
    save_folder = tmp_path / "World"
    session = _minimal_session(baseline_identical=True)
    session.level_path = save_folder / "Level.sav"
    session.player = None
    session.player_path.parent.mkdir(parents=True)

    session._verify_player_source()
    session.player_path.write_bytes(b"new-player")

    with pytest.raises(session_module.SourceChangedError):
        session._verify_player_source()


def _character_entry(instance_id: str, marker: str) -> dict:
    return {
        "key": {"InstanceId": {"value": instance_id}},
        "value": {"SaveParameter": {"value": {"Marker": marker}}},
    }


def _decoded_with_character_entries(entries: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(
        gvas=SimpleNamespace(
            properties={
                "worldSaveData": {
                    "value": {
                        "CharacterSaveParameterMap": {"value": entries},
                    }
                }
            }
        )
    )


@pytest.mark.parametrize("mutation", ["change", "delete", "reorder"])
def test_protected_entries_detect_duplicate_instance_mutation_deletion_and_order(
    mutation: str,
) -> None:
    duplicate_id = "D" * 32
    baseline_entries = [
        _character_entry(duplicate_id, "first"),
        _character_entry(duplicate_id, "second"),
    ]
    session = _minimal_session(baseline_identical=True)
    session.protected_entry_digests = {
        session_module._protected_entry_key(index, entry): (
            session_module.semantic_digest(entry)
        )
        for index, entry in enumerate(baseline_entries)
    }
    candidate_entries = deepcopy(baseline_entries)
    if mutation == "change":
        candidate_entries[0]["value"]["SaveParameter"]["value"]["Marker"] = (
            "changed"
        )
    elif mutation == "delete":
        del candidate_entries[0]
    else:
        candidate_entries.reverse()

    with pytest.raises(session_module.SaveVerificationError, match="対象外"):
        session._verify_protected_entries(
            _decoded_with_character_entries(candidate_entries)
        )


def test_protected_entries_accept_exact_duplicate_id_sequence() -> None:
    duplicate_id = "D" * 32
    entries = [
        _character_entry(duplicate_id, "first"),
        _character_entry(duplicate_id, "second"),
    ]
    session = _minimal_session(baseline_identical=True)
    session.protected_entry_digests = {
        session_module._protected_entry_key(index, entry): (
            session_module.semantic_digest(entry)
        )
        for index, entry in enumerate(entries)
    }

    session._verify_protected_entries(
        _decoded_with_character_entries(deepcopy(entries))
    )
