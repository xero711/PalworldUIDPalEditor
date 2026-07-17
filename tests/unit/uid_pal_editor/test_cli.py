from __future__ import annotations

import runpy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.dynamic_importer import import_from


cli = import_from("uid_pal_editor.cli")
session_module = import_from("uid_pal_editor.session")
config_module = import_from("uid_pal_editor.config")
ROOT = Path(__file__).resolve().parents[3]
GAME_DATA = ROOT / "resources" / "game_data"


def test_main_entrypoint_honors_utf8_protocol_request(monkeypatch):
    class RecordingStream:
        encoding = "cp932"

        def __init__(self):
            self.calls = []

        def reconfigure(self, **kwargs):
            self.calls.append(kwargs)

        def write(self, text):
            return len(text)

        def flush(self):
            return None

    stdout = RecordingStream()
    stderr = RecordingStream()
    monkeypatch.setenv("PYTHONUTF8", "1")
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    runpy.run_path(str(ROOT / "main.py"), run_name="uid_editor_encoding_probe")

    assert stdout.calls == [{"encoding": "utf-8", "errors": "strict"}]
    assert stderr.calls == [{"encoding": "utf-8", "errors": "strict"}]


@pytest.mark.parametrize(
    ("arguments", "missing_option"),
    [
        (["scan"], "--save"),
        (["find-player", "--save", "Level.sav"], "--uid"),
        (
            [
                "export-pals",
                "--save",
                "Level.sav",
                "--uid",
                "UID01234567000000000000000000000000",
            ],
            "--out",
        ),
    ],
)
def test_required_argument_errors_are_fully_japanese(capsys, arguments, missing_option):
    parser = cli.build_parser()

    with pytest.raises(SystemExit) as caught:
        parser.parse_args(arguments)

    assert caught.value.code == 2
    error = capsys.readouterr().err
    assert "使用法:" in error
    assert "エラー:" in error
    assert f"次の引数は必須です: {missing_option}" in error
    assert "usage:" not in error
    assert "error:" not in error
    assert "the following arguments are required" not in error


def test_main_entrypoint_uses_japanese_required_argument_error(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [str(ROOT / "main.py"), "scan"])

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(ROOT / "main.py"), run_name="__main__")

    assert caught.value.code == 2
    error = capsys.readouterr().err
    assert "次の引数は必須です: --save" in error
    assert "the following arguments are required" not in error


@pytest.mark.parametrize(
    ("arguments", "japanese", "english"),
    [
        (["scan", "--save"], "には値が1つ必要です", "expected one argument"),
        (["unknown-command"], "選択値", "invalid choice"),
        (["scan", "--save", "Level.sav", "--future"], "認識できない引数", "unrecognized arguments"),
    ],
)
def test_common_argument_errors_do_not_fall_back_to_english(
    capsys, arguments, japanese, english
):
    parser = cli.build_parser()

    with pytest.raises(SystemExit) as caught:
        parser.parse_args(arguments)

    assert caught.value.code == 2
    error = capsys.readouterr().err
    assert "エラー:" in error
    assert japanese in error
    assert english not in error


def test_batch_launcher_errors_are_japanese_and_utf8_enabled():
    source = (ROOT / "run_uid_editor.bat").read_text(encoding="utf-8")

    assert "chcp 65001" in source
    assert "[エラー]" in source
    assert "Pythonランチャー" in source
    assert "64ビット版Python 3.13が必要です" in source
    assert "[ERROR]" not in source
    assert "was not found" not in source
    assert "is required" not in source


def test_wpf_mutation_commands_accept_machine_readable_contract_options():
    parser = cli.build_parser()
    source_hash = "A" * 64

    imported = parser.parse_args(
        [
            "import-pals",
            "--save",
            "Level.sav",
            "--uid",
            "UID01234567000000000000000000000000",
            "--in",
            "pals.json",
            "--dry-run",
            "--skip-opening-backup",
            "--expected-source-sha256",
            source_hash,
            "--expected-input-sha256",
            "C" * 64,
            "--expected-player-sha256",
            "E" * 64,
            "--json",
        ]
    )
    duplicated = parser.parse_args(
        [
            "duplicate-pal",
            "--save",
            "Level.sav",
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "B" * 32,
            "--count",
            "1",
            "--new-instance-id",
            "D" * 32,
            "--expected-source-sha256",
            source_hash,
            "--expected-player-sha256",
            "E" * 64,
            "--expected-plan-sha256",
            "F" * 64,
            "--json",
        ]
    )
    deleted = parser.parse_args(
        [
            "delete-pals",
            "--save",
            "Level.sav",
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "B" * 32,
            "--instance-id",
            "C" * 32,
            "--expected-source-sha256",
            source_hash,
            "--expected-player-sha256",
            "E" * 64,
            "--expected-plan-sha256",
            "F" * 64,
            "--json",
        ]
    )

    assert imported.json_output is True
    assert imported.skip_opening_backup is True
    assert imported.expected_source_sha256 == source_hash
    assert imported.expected_input_sha256 == "C" * 64
    assert imported.expected_player_sha256 == "E" * 64
    assert duplicated.json_output is True
    assert duplicated.expected_source_sha256 == source_hash
    assert duplicated.expected_player_sha256 == "E" * 64
    assert duplicated.expected_plan_sha256 == "F" * 64
    assert duplicated.count == 1
    assert duplicated.new_instance_id == ["D" * 32]
    assert deleted.json_output is True
    assert deleted.instance_id == ["B" * 32, "C" * 32]
    assert deleted.expected_source_sha256 == source_hash
    assert deleted.expected_player_sha256 == "E" * 64
    assert deleted.expected_plan_sha256 == "F" * 64


def test_import_dry_run_can_skip_opening_backup(monkeypatch, tmp_path) -> None:
    input_path = tmp_path / "pals.json"
    input_path.write_text('{"pals": []}', encoding="utf-8")
    opened_with = []

    class FakeSession:
        def import_payload(self, payload):
            assert payload == {"pals": []}
            return SimpleNamespace(
                processed_count=0,
                matched_count=0,
                applied_count=0,
                changed_count=0,
                skipped_count=0,
                warnings=(),
            )

        def changes(self):
            return []

    def open_without_backup(_args, *, backup_before_open):
        opened_with.append(backup_before_open)
        return FakeSession()

    monkeypatch.setattr(cli, "_open", open_without_backup)
    args = cli.build_parser().parse_args(
        [
            "import-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--in",
            str(input_path),
            "--dry-run",
            "--skip-opening-backup",
        ]
    )

    assert cli.command_import_pals(args) == 0
    assert opened_with == [False]


def test_import_rejects_skip_opening_backup_without_explicit_dry_run(
    monkeypatch, tmp_path
) -> None:
    opened = False

    def fail_open(*_args, **_kwargs):
        nonlocal opened
        opened = True
        raise AssertionError("invalid option combination must fail before open")

    monkeypatch.setattr(cli, "_open", fail_open)
    args = cli.build_parser().parse_args(
        [
            "import-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--in",
            str(tmp_path / "pals.json"),
            "--skip-opening-backup",
        ]
    )

    with pytest.raises(ValueError, match="--skip-opening-backup.*--dry-run"):
        cli.command_import_pals(args)
    assert opened is False


def test_export_fast_read_only_uses_compact_nonduplicated_gui_contract(
    monkeypatch, capsys, tmp_path
) -> None:
    output = tmp_path / "gui-export.json"
    opened_with = []
    export_options = []

    class FakeSession:
        records = [object(), object()]
        opening_backup = None

        def export_payload(self, *, include_catalog_metadata):
            export_options.append(include_catalog_metadata)
            return {
                "target_player_uid": "A" * 32,
                "pals": [
                    {"instance_id": "B" * 32, "level": 80},
                    {"instance_id": "C" * 32, "level": 79},
                ],
            }

    def open_fast(_args, *, backup_before_open, fast_read_only):
        opened_with.append((backup_before_open, fast_read_only))
        return FakeSession()

    monkeypatch.setattr(cli, "_open", open_fast)
    args = cli.build_parser().parse_args(
        [
            "export-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "A" * 32,
            "--out",
            str(output),
            "--fast-read-only",
        ]
    )

    assert cli.command_export_pals(args) == 0
    assert opened_with == [(False, True)]
    assert export_options == [False]
    rendered = output.read_text(encoding="utf-8")
    assert json.loads(rendered)["pals"][1]["level"] == 79
    assert "\n  " not in rendered
    assert "高速読取専用モード" in capsys.readouterr().out


def test_ui_catalog_parser_accepts_compact_gui_protocol() -> None:
    parsed = cli.build_parser().parse_args(["ui-catalog", "--compact"])

    assert parsed.compact is True


def test_create_backup_json_contract_is_single_document(monkeypatch, capsys, tmp_path):
    backup = tmp_path / "tool_backups" / "2026-07-15_12-00-00"
    monkeypatch.setattr(cli, "create_backup", lambda _save: backup)
    args = cli.build_parser().parse_args(
        ["create-backup", "--save", str(tmp_path), "--json"]
    )

    assert cli.command_create_backup(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "protocol_version": 1,
        "command": "create-backup",
        "status": "created",
        "applied": False,
        "backup_path": str(backup),
    }


def test_ui_catalog_exposes_player_forms_and_per_pal_skill_contract(monkeypatch, capsys):
    captured = {}
    real_json_dumps = json.dumps

    def capture_json(payload, **_kwargs):
        captured.update(payload)
        return "{}"

    monkeypatch.setattr(cli.json, "dumps", capture_json)
    args = cli.build_parser().parse_args(
        ["ui-catalog", "--game-data", str(GAME_DATA)]
    )

    assert cli.command_ui_catalog(args) == 0
    assert capsys.readouterr().out == "{}\n"
    assert captured["official_roster_count"] == 287
    assert captured["selectable_character_count"] == 289
    assert captured["counts"]["pal_characters"] == 753
    assert len(captured["characters"]) == 753
    assert len(captured["selectable_characters"]) == 289
    assert len(captured["default_active_skill_ids"]) == 105
    assert len(captured["default_passive_skill_ids"]) == 115
    assert tuple(captured["work_suitability_ids"]) == cli.WORK_SUITABILITY_ORDER
    assert len(captured["work_suitability_ids"]) == 13
    assert captured["limits"]["work_suitability"] == 10
    assert captured["limits"]["duplicate_count"] == 100
    assert captured["limits"]["delete_count"] == 100
    assert len(captured["character_skill_sets"]) == 753
    assert "Anubis" in captured["character_skill_sets"]
    assert "Boss_Anubis" in captured["character_skill_sets"]
    assert "Human" not in captured["character_skill_sets"]

    anubis = captured["character_skill_sets"]["Anubis"]
    assert "Unique_Anubis_GroundPunch" in anubis["active_skills"]
    assert "Unique_SheepBall_Roll" not in anubis["active_skills"]
    assert "FireBall" not in anubis["active_skills"]
    assert "FireBall" in captured["default_active_skill_ids"]
    assert anubis["active_skill_details"]["Unique_Anubis_GroundPunch"]["source"] == (
        "levelup"
    )
    assert anubis["active_skill_details"]["Unique_Anubis_GroundPunch"]["level"] == 40
    assert (
        set(anubis["active_skills"]) | set(captured["default_active_skill_ids"])
    ) >= {"Unique_Anubis_GroundPunch", "FireBall"}

    boss = captured["character_skill_sets"]["Boss_Anubis"]
    assert "BlizzardLance" in boss["active_skills"]
    assert boss["active_skill_details"]["BlizzardLance"]["source"] == "egg"

    active = {item["id"]: item for item in captured["active_skills"]}
    assert active["AirCanon"]["detail"].startswith("無属性 / 威力 40 / CT 2秒")
    passive = {item["id"]: item for item in captured["passives"]}
    assert passive["Legend"]["detail"].startswith("限定・継承可能 / ランク 4 / ")
    assert "攻撃" in passive["Legend"]["detail"]

    # Universal metadata must exist only once at the root; this guards against
    # regressing to the 28 MB 753x105 repetition that delayed WPF startup.
    encoded = real_json_dumps(captured, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    assert len(encoded) < 12_000_000


def test_json_command_failure_returns_structured_error(monkeypatch, capsys, tmp_path):
    def fail(_args):
        raise RuntimeError("テスト失敗")

    monkeypatch.setitem(cli.COMMANDS, "create-backup", fail)

    assert cli.main(["create-backup", "--save", str(tmp_path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["protocol_version"] == 1
    assert payload["status"] == "error"
    assert payload["applied"] is False
    assert payload["error"] == {"type": "RuntimeError", "message": "テスト失敗"}


def test_gui_json_commit_requires_prior_verification_tokens(tmp_path):
    parser = cli.build_parser()
    uid = "UID01234567000000000000000000000000"
    imported = parser.parse_args(
        [
            "import-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            uid,
            "--in",
            str(tmp_path / "pals.json"),
            "--yes",
            "--json",
        ]
    )
    duplicated = parser.parse_args(
        [
            "duplicate-pal",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            uid,
            "--instance-id",
            "B" * 32,
            "--yes",
            "--json",
        ]
    )
    deleted = parser.parse_args(
        [
            "delete-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            uid,
            "--instance-id",
            "B" * 32,
            "--yes",
            "--json",
        ]
    )

    with pytest.raises(ValueError, match="expected-source-sha256"):
        cli.command_import_pals(imported)
    with pytest.raises(ValueError, match="new-instance-id"):
        cli.command_duplicate_pal(duplicated)
    with pytest.raises(ValueError, match="expected-source-sha256"):
        cli.command_delete_pals(deleted)


@pytest.mark.parametrize("count", [0, -1, 101])
def test_duplicate_count_is_rejected_before_opening_session(monkeypatch, tmp_path, count):
    opened = False

    def fail_open(_args):
        nonlocal opened
        opened = True
        raise AssertionError("invalid count must be rejected before SaveSession.open")

    monkeypatch.setattr(cli, "_open", fail_open)
    args = cli.build_parser().parse_args(
        [
            "duplicate-pal",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "B" * 32,
            "--count",
            str(count),
            "--dry-run",
            "--json",
        ]
    )

    with pytest.raises(ValueError, match="--count"):
        cli.command_duplicate_pal(args)
    assert opened is False


def test_duplicate_config_has_absolute_safety_ceiling():
    configured = config_module.ToolConfig(max_duplicate_count=961)

    with pytest.raises(ValueError, match="絶対安全上限"):
        configured.validate()


def test_duplicate_commit_requires_one_planned_id_per_copy(tmp_path):
    args = cli.build_parser().parse_args(
        [
            "duplicate-pal",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "B" * 32,
            "--count",
            "2",
            "--new-instance-id",
            "C" * 32,
            "--expected-source-sha256",
            "A" * 64,
            "--expected-player-sha256",
            "D" * 64,
            "--yes",
            "--json",
        ]
    )

    with pytest.raises(ValueError, match="体数分"):
        cli.command_duplicate_pal(args)


def test_duplicate_batch_uses_one_session_save_and_returns_exact_plan(
    monkeypatch, capsys, tmp_path
):
    planned_ids = ["B" * 32, "C" * 32, "D" * 32]
    results = [
        SimpleNamespace(
            source_instance_id="A" * 32,
            new_instance_id=value,
            target_container_id="E" * 32,
            slot_index=index + 4,
        )
        for index, value in enumerate(planned_ids)
    ]

    class FakeSession:
        def __init__(self):
            self.save_count = 0
            self.received = None
            self.records = [SimpleNamespace(instance_id="A" * 32)]

        def _snapshot_record(self, _record):
            return {
                "character_id": "KabukiMan",
                "nickname": "Source",
                "level": 54,
                "exp": 5565072,
                "hp": 1000,
                "passive_skills": ["CraftSpeed_up2", "Nocturnal"],
            }

        def duplicate_pals(self, instance_id, count, *, new_instance_ids):
            self.received = (instance_id, count, list(new_instance_ids))
            return results

        def changes(self):
            return [{"operation": "add"} for _ in results]

        def save(self, *, force_server_running):
            assert force_server_running is False
            self.save_count += 1
            return tmp_path / "Level.sav"

    session = FakeSession()
    monkeypatch.setattr(cli, "_open", lambda _args: session)
    monkeypatch.setattr(cli, "_verify_expected_source", lambda *_args: None)
    monkeypatch.setattr(cli, "_verify_expected_player", lambda *_args: None)
    monkeypatch.setattr(
        cli,
        "_operation_result_payload",
        lambda command, **kwargs: {
            "command": command,
            "status": kwargs["status"],
            "applied": kwargs["applied"],
            "saved_path": str(kwargs.get("saved_path", "")),
        },
    )
    arguments = [
        "duplicate-pal",
        "--save",
        str(tmp_path / "Level.sav"),
        "--uid",
        "UID01234567000000000000000000000000",
        "--instance-id",
        "A" * 32,
        "--count",
        "3",
        "--yes",
        "--json",
        "--expected-source-sha256",
        "1" * 64,
        "--expected-player-sha256",
        "2" * 64,
    ]
    for value in planned_ids:
        arguments.extend(["--new-instance-id", value])
    expected_plan = [
        {
            "source_instance_id": result.source_instance_id,
            "new_instance_id": result.new_instance_id,
            "target_container_id": result.target_container_id,
            "slot_index": result.slot_index,
        }
        for result in results
    ]
    expected_plan_sha = cli.sha256_bytes(
        json.dumps(
            expected_plan,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    arguments.extend(["--expected-plan-sha256", expected_plan_sha])
    args = cli.build_parser().parse_args(arguments)

    assert cli.command_duplicate_pal(args) == 0
    payload = json.loads(capsys.readouterr().out)

    assert session.received == ("A" * 32, 3, planned_ids)
    assert session.save_count == 1
    assert payload["applied"] is True
    assert payload["duplicate_count"] == 3
    assert [item["new_instance_id"] for item in payload["duplicates"]] == planned_ids
    assert [item["slot_index"] for item in payload["duplicates"]] == [4, 5, 6]
    assert payload["duplicate_plan_sha256"] == expected_plan_sha
    assert payload["source_snapshot"]["instance_id"] == "A" * 32
    assert payload["source_snapshot"]["level"] == 54
    assert payload["source_snapshot"]["passive_skills"] == [
        "CraftSpeed_up2",
        "Nocturnal",
    ]
    assert len(payload["source_snapshot_sha256"]) == 64
    assert "duplicate" not in payload


def test_duplicate_commit_rejects_changed_plan_before_save(monkeypatch, tmp_path):
    result = SimpleNamespace(
        source_instance_id="A" * 32,
        new_instance_id="B" * 32,
        target_container_id="C" * 32,
        slot_index=7,
    )

    class FakeSession:
        saved = False
        records = [SimpleNamespace(instance_id="A" * 32)]

        def _snapshot_record(self, _record):
            return {
                "character_id": "KabukiMan",
                "nickname": "Source",
                "level": 54,
                "exp": 5565072,
                "hp": 1000,
                "passive_skills": ["CraftSpeed_up2", "Nocturnal"],
            }

        def duplicate_pals(self, *_args, **_kwargs):
            return [result]

        def changes(self):
            return [{"operation": "add"}]

        def save(self, **_kwargs):
            self.saved = True
            raise AssertionError("changed plan must not be saved")

    fake = FakeSession()
    monkeypatch.setattr(cli, "_open", lambda _args: fake)
    monkeypatch.setattr(cli, "_verify_expected_source", lambda *_args: None)
    monkeypatch.setattr(cli, "_verify_expected_player", lambda *_args: None)
    args = cli.build_parser().parse_args(
        [
            "duplicate-pal",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "A" * 32,
            "--count",
            "1",
            "--new-instance-id",
            "B" * 32,
            "--expected-source-sha256",
            "1" * 64,
            "--expected-player-sha256",
            "2" * 64,
            "--expected-plan-sha256",
            "F" * 64,
            "--yes",
            "--json",
        ]
    )

    with pytest.raises(session_module.SourceChangedError, match="計画"):
        cli.command_duplicate_pal(args)
    assert fake.saved is False


def test_delete_batch_uses_one_session_save_and_returns_exact_plan(
    monkeypatch, capsys, tmp_path
):
    plans = [
        {
            "instance_id": "A" * 32,
            "character_id": "SheepBall",
            "nickname": "one",
            "level": 20,
            "location": "Party",
            "target_container_id": "D" * 32,
            "slot_index": 0,
            "group_id": "E" * 32,
            "character_entry_index": 4,
            "character_entry_sha256": "1" * 64,
            "container_slot_sha256": "2" * 64,
            "group_handle_sha256": "3" * 64,
        },
        {
            "instance_id": "B" * 32,
            "character_id": "Anubis",
            "nickname": "two",
            "level": 30,
            "location": "PalBox",
            "target_container_id": "F" * 32,
            "slot_index": 8,
            "group_id": "E" * 32,
            "character_entry_index": 9,
            "character_entry_sha256": "4" * 64,
            "container_slot_sha256": "5" * 64,
            "group_handle_sha256": "6" * 64,
        },
    ]

    class Result:
        def __init__(self, payload):
            self.payload = payload

        def to_dict(self):
            return dict(self.payload)

    class FakeSession:
        def __init__(self):
            self.received = None
            self.save_count = 0

        def delete_pals(self, instance_ids):
            self.received = list(instance_ids)
            return [Result(item) for item in plans]

        def changes(self):
            return [{"operation": "delete"} for _ in plans]

        def save(self, *, force_server_running):
            assert force_server_running is False
            self.save_count += 1
            return tmp_path / "Level.sav"

    fake = FakeSession()
    monkeypatch.setattr(cli, "_open", lambda _args: fake)
    monkeypatch.setattr(cli, "_verify_expected_source", lambda *_args: None)
    monkeypatch.setattr(cli, "_verify_expected_player", lambda *_args: None)
    monkeypatch.setattr(
        cli,
        "_operation_result_payload",
        lambda command, **kwargs: {
            "command": command,
            "status": kwargs["status"],
            "applied": kwargs["applied"],
            "saved_path": str(kwargs.get("saved_path", "")),
        },
    )
    plan_sha = cli.sha256_bytes(
        json.dumps(
            plans,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    args = cli.build_parser().parse_args(
        [
            "delete-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "A" * 32,
            "--instance-id",
            "B" * 32,
            "--expected-source-sha256",
            "7" * 64,
            "--expected-player-sha256",
            "8" * 64,
            "--expected-plan-sha256",
            plan_sha,
            "--yes",
            "--json",
        ]
    )

    assert cli.command_delete_pals(args) == 0
    payload = json.loads(capsys.readouterr().out)

    assert fake.received == ["A" * 32, "B" * 32]
    assert fake.save_count == 1
    assert payload["command"] == "delete-pals"
    assert payload["applied"] is True
    assert payload["deletion_count"] == 2
    assert payload["deletions"] == plans
    assert payload["delete_plan_sha256"] == plan_sha


def test_delete_commit_rejects_changed_plan_before_save(monkeypatch, tmp_path):
    class Result:
        def to_dict(self):
            return {
                "instance_id": "A" * 32,
                "character_id": "SheepBall",
                "target_container_id": "D" * 32,
                "slot_index": 0,
            }

    class FakeSession:
        saved = False

        def delete_pals(self, _instance_ids):
            return [Result()]

        def changes(self):
            return [{"operation": "delete"}]

        def save(self, **_kwargs):
            self.saved = True
            raise AssertionError("changed deletion plan must not be saved")

    fake = FakeSession()
    monkeypatch.setattr(cli, "_open", lambda _args: fake)
    monkeypatch.setattr(cli, "_verify_expected_source", lambda *_args: None)
    monkeypatch.setattr(cli, "_verify_expected_player", lambda *_args: None)
    args = cli.build_parser().parse_args(
        [
            "delete-pals",
            "--save",
            str(tmp_path / "Level.sav"),
            "--uid",
            "UID01234567000000000000000000000000",
            "--instance-id",
            "A" * 32,
            "--expected-source-sha256",
            "1" * 64,
            "--expected-player-sha256",
            "2" * 64,
            "--expected-plan-sha256",
            "F" * 64,
            "--yes",
            "--json",
        ]
    )

    with pytest.raises(session_module.SourceChangedError, match="計画"):
        cli.command_delete_pals(args)
    assert fake.saved is False
