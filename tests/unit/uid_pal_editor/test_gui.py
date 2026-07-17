from __future__ import annotations

import inspect
import re
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from uid_pal_editor import editing, gui, safety
from uid_pal_editor.catalog import GameDataCatalog
from uid_pal_editor.config import ToolConfig
from uid_pal_editor.session import SaveSession
from uid_pal_editor.skill_picker import build_skill_options, filter_skill_options


ROOT = Path(__file__).resolve().parents[3]
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)\+(\d+)\+(\d+)$")


def _parse_geometry(value: str) -> tuple[int, int, int, int]:
    match = _GEOMETRY_RE.fullmatch(value)
    assert match is not None, f"Tk geometryとして解釈できません: {value!r}"
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


class _FakeButton:
    def __init__(self) -> None:
        self.state = ""

    def configure(self, **kwargs: object) -> None:
        if "state" in kwargs:
            self.state = str(kwargs["state"])


def test_server_running_notice_is_inline_and_japanese() -> None:
    messages: list[str] = []
    app = object.__new__(gui.UIDPalEditorApp)
    app.server_warning_var = SimpleNamespace(set=messages.append)

    app._set_server_safety_notice(
        safety.ServerProcessStatus(True, ("PalServer.exe",))
    )

    assert messages == [
        "⚠ 安全確認: PalServerが起動中です。閲覧と編集内容の準備はできますが、"
        "保存する前にサーバーを停止してください。（検出: PalServer.exe）"
    ]
    assert "PalServer warning" not in messages[0]


def test_stopped_server_clears_inline_notice() -> None:
    messages: list[str] = []
    app = object.__new__(gui.UIDPalEditorApp)
    app.server_warning_var = SimpleNamespace(set=messages.append)

    app._set_server_safety_notice(safety.ServerProcessStatus(True))

    assert messages == [""]


def test_display_values_and_locations_are_japanese() -> None:
    assert gui._display_value(True, "bool", field="awakening") == "はい"
    assert gui._display_value(False, "bool", field="awakening") == "いいえ"
    assert gui._display_value("EPalGenderType::Male", "text", field="gender") == "オス"
    assert gui._display_value("EPalGenderType::Female", "text", field="gender") == "メス"
    assert gui._location_label("Party") == "手持ち"
    assert gui._location_label("PalBox") == "パルボックス"
    assert gui._location_label("BaseWorker") == "拠点配置"


def test_gui_validation_message_is_localized_without_translating_ids() -> None:
    message = gui._japanese_user_text("Unknown passive skill ID: Passive_Foo")

    assert message == "不明なパッシブスキルIDです: Passive_Foo"


def test_draft_projection_precedes_numeric_bound_restoration() -> None:
    snapshot = {
        "level": 5,
        "exp": 160,
        "hp": 500.0,
        "attack_iv": 20,
        "passive_skills": ["Runner"],
        "awakening": False,
    }
    draft = {
        "level": "10",
        "exp": "810",
        "hp": "900.000",
        "passive_skills": "Runner\nMusclehead",
        "awakening": "はい",
        # Incomplete hand input must not replace the last persisted value.
        "attack_iv": "整数入力中",
        "future_field": "preserve",
    }

    projected = gui._snapshot_with_draft_values(snapshot, draft)

    assert projected == {
        "level": 10,
        "exp": 810,
        "hp": 900.0,
        "attack_iv": 20,
        "passive_skills": ["Runner", "Musclehead"],
        "awakening": True,
    }
    assert snapshot["level"] == 5
    assert snapshot["exp"] == 160


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "max_hp is calculated by Palworld 1.0 and is read-only; edit Level, IV, Soul, condensation, friendship, awakening, or passives instead",
            "最大HP（ゲーム計算・読取専用） はPalworld 1.0のゲーム計算値で直接編集できません。レベル、個体値、ソウル、濃縮、親密度、覚醒、またはパッシブを変更してください",
        ),
        (
            "exp must be 843..1129 for level 10 in this Palworld build",
            "このPalworldビルドでは、レベル10の経験値を843～1129の範囲で指定してください",
        ),
        (
            "current hp (900) cannot exceed this Pal's game-calculated maximum (800) after these changes; include hp at or below 800 in the same edit",
            "変更後の現在HP（900）がゲーム計算上の最大HP（800）を超えます。同じ編集で現在HPを800以下にしてください",
        ),
    ],
)
def test_new_game_limit_messages_are_fully_localized(
    source: str, expected: str
) -> None:
    assert gui._japanese_user_text(source) == expected


def test_paledit_style_ui_contract_is_present_in_source() -> None:
    """Keep the PalEdit-inspired controls covered even on headless CI hosts."""

    source = inspect.getsource(gui.UIDPalEditorApp)

    assert "ttk.Notebook" in source
    assert "search_var" in source
    assert "search_entry" in source
    assert "location_filter_var" in source
    assert "location_filter_combo" in source
    assert "detail_notebook" in source
    assert "duplicate_button" in source
    assert "_duplicate_current" in source

    for label in (
        "検索",
        "場所",
        "アイコン",
        "基本",
        "スキル",
        "個体値・強化",
        "作業・詳細",
        "パルを複製",
        "パルを複製しますか？",
        "パルボックスの最初の空きスロット",
        "新しいInstanceId",
        "保存するまではLevel.sav",
    ):
        assert label in source


@pytest.mark.parametrize(
    (
        "selection_matches",
        "busy",
        "inspection_only",
        "has_detail",
        "readonly",
        "expected_state",
    ),
    (
        (True, False, False, True, False, "normal"),
        (False, False, False, True, False, "disabled"),
        (True, True, False, True, False, "disabled"),
        (True, False, True, True, False, "disabled"),
        (True, False, False, False, False, "disabled"),
        (True, False, False, True, True, "disabled"),
    ),
)
def test_duplicate_button_follows_editability_guards(
    selection_matches: bool,
    busy: bool,
    inspection_only: bool,
    has_detail: bool,
    readonly: bool,
    expected_state: str,
) -> None:
    app = object.__new__(gui.UIDPalEditorApp)
    app._busy = busy
    app._selection_matches_session = lambda: selection_matches
    app._session_inspection_only = lambda: inspection_only
    app._detail_record = SimpleNamespace(readonly=readonly) if has_detail else None
    app._form_snapshot = {"readonly": readonly}
    app.action_buttons = []
    app.import_button = _FakeButton()
    app.save_button = _FakeButton()
    app.apply_button = _FakeButton()
    app.duplicate_button = _FakeButton()
    app.character_change_button = _FakeButton()

    app._set_session_actions(True)

    assert app.duplicate_button.state == expected_state
    assert app.character_change_button.state == expected_state


def test_running_server_does_not_block_in_memory_duplicate_staging() -> None:
    """Saving remains protected by SaveSession's existing process guard."""

    app = object.__new__(gui.UIDPalEditorApp)
    app._busy = False
    app._selection_matches_session = lambda: True
    app._session_inspection_only = lambda: False
    app._detail_record = SimpleNamespace(readonly=False)
    app._form_snapshot = {"readonly": False}
    app.session = SimpleNamespace(
        server_status=safety.ServerProcessStatus(True, ("PalServer.exe",))
    )
    app.action_buttons = []
    app.import_button = _FakeButton()
    app.save_button = _FakeButton()
    app.apply_button = _FakeButton()
    app.duplicate_button = _FakeButton()
    app.character_change_button = _FakeButton()

    app._set_session_actions(True)

    assert app.duplicate_button.state == "normal"
    assert app.character_change_button.state == "normal"


class _FakeVariable:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


class _FakeStateWidget:
    def __init__(self, state: str = "readonly") -> None:
        self.state = state

    def cget(self, key: str) -> str:
        assert key == "state"
        return self.state


class _FakePortrait:
    def __init__(self) -> None:
        self.options: dict[str, Any] = {}

    def configure(self, **kwargs: Any) -> None:
        self.options.update(kwargs)


class _FakeSkillPicker:
    def __init__(self, ids: tuple[str, ...] = ()) -> None:
        self.ids = list(ids)
        self.catalog_calls: list[tuple[Any, str, tuple[str, ...]]] = []
        self.enabled = True

    def get_ids(self) -> list[str]:
        return list(self.ids)

    def set_ids(self, values: Any) -> None:
        self.ids = [str(item) for item in values]

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def is_enabled(self) -> bool:
        return self.enabled

    def set_catalog(
        self,
        catalog: Any,
        character_id: str = "",
        mastered_ids: Any = (),
    ) -> None:
        self.catalog_calls.append(
            (catalog, character_id, tuple(str(item) for item in mastered_ids))
        )


def test_pal_picker_callback_is_wired_to_exact_character_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen: list[str] = []
    captured: dict[str, Any] = {}
    catalog = object()

    class FakeDialog:
        def __init__(self, parent: Any, received_catalog: Any, **kwargs: Any) -> None:
            captured.update(
                parent=parent,
                catalog=received_catalog,
                current_id=kwargs["current_id"],
                callback=kwargs["on_select"],
                icon_provider=kwargs["icon_provider"],
            )
            # The dialog owns label-to-ID mapping; GUI receives only its exact
            # canonical CharacterID, never parsed presentation text.
            kwargs["on_select"]("FireKirin")

    monkeypatch.setattr(gui, "PalPickerDialog", FakeDialog)
    app = object.__new__(gui.UIDPalEditorApp)
    app.root = object()
    app.session = SimpleNamespace(catalog=catalog)
    app._detail_record = object()
    app._widget_is_enabled = lambda field: field == "character_id"
    app._widget_text = lambda field: "SheepBall"
    app._select_character_id = chosen.append
    app.icon_provider = object()
    app._theme_palette = None
    app._theme_state = None
    app._pal_picker_dialog = None
    app._apply_tk_palette = lambda *_args, **_kwargs: None

    app._open_pal_picker()

    assert captured["parent"] is app.root
    assert captured["catalog"] is catalog
    assert captured["current_id"] == "SheepBall"
    assert captured["icon_provider"] is app.icon_provider
    assert chosen == ["FireKirin"]


def test_legacy_character_options_are_selectable_only_and_preserve_exact_current() -> None:
    class Catalog:
        character_ids = frozenset({"SheepBall", "Anubis", "Boss_Internal"})
        selectable_character_ids = frozenset({"SheepBall", "Anubis"})

        @staticmethod
        def character_data(character_id: str) -> dict[str, Any]:
            return {
                "name_ja_JP": {
                    "sheepball": "モコロン",
                    "anubis": "アヌビス",
                    "boss_internal": "内部ボス",
                }.get(character_id.casefold(), character_id),
            }

        @staticmethod
        def character_name(character_id: str) -> str:
            return character_id

    app = object.__new__(gui.UIDPalEditorApp)
    app.field_widgets = {}

    app._configure_character_options(Catalog(), current_id="sheepball")

    assert set(app._character_label_to_id.values()) == {"sheepball", "Anubis"}
    assert "SheepBall" not in app._character_label_to_id.values()
    assert "Boss_Internal" not in app._character_label_to_id.values()
    current_label = app._character_id_to_label["sheepball"]
    assert app._character_label_to_id[current_label] == "sheepball"


def test_character_id_activation_opens_picker_and_consumes_input_event() -> None:
    """The ID field and its label share one keyboard/mouse activation path."""

    opened: list[bool] = []
    app = object.__new__(gui.UIDPalEditorApp)
    app._open_pal_picker = lambda: opened.append(True)

    result = app._on_character_id_activate(SimpleNamespace())

    assert result == "break"
    assert opened == [True]


def test_existing_pal_picker_is_raised_instead_of_opening_a_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[str] = []

    class ExistingDialog:
        def winfo_exists(self) -> bool:
            return True

        def deiconify(self) -> None:
            actions.append("deiconify")

        def lift(self) -> None:
            actions.append("lift")

        def focus_force(self) -> None:
            actions.append("focus")

    def fail_if_constructed(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("既存のパル一覧がある間は二重起動してはいけません")

    monkeypatch.setattr(gui, "PalPickerDialog", fail_if_constructed)
    app = object.__new__(gui.UIDPalEditorApp)
    app.root = object()
    app.session = SimpleNamespace(catalog=object())
    app._detail_record = object()
    app._widget_is_enabled = lambda field: field == "character_id"
    app._widget_text = lambda field: "SheepBall"
    app.icon_provider = object()
    app._theme_palette = None
    app._theme_state = None
    app._apply_tk_palette = lambda *_args, **_kwargs: None
    app._pal_picker_dialog = ExistingDialog()

    app._open_pal_picker()

    assert actions == ["deiconify", "lift", "focus"]


def test_selecting_pal_immediately_refreshes_title_portrait_and_skill_context() -> None:
    catalog = SimpleNamespace(
        character_name=lambda character_id: {
            "SheepBall": "モコロン",
            "FireKirin": "ホルス",
        }.get(character_id),
    )
    mastered = _FakeSkillPicker(("EPalWazaID::FireBall",))
    active = _FakeSkillPicker()
    passive = _FakeSkillPicker()
    portrait = _FakePortrait()
    requested_icons: list[tuple[str, str]] = []
    captured_drafts: list[bool] = []

    app = object.__new__(gui.UIDPalEditorApp)
    app.session = SimpleNamespace(catalog=catalog)
    app._detail_record = object()
    app.numeric_editors = {}
    app.field_texts = {}
    app.field_vars = {
        "character_id": _FakeVariable("モコロン  [SheepBall]"),
        "nickname": _FakeVariable(""),
    }
    app.field_widgets = {"character_id": _FakeStateWidget("readonly")}
    app._character_label_to_id = {
        "モコロン  [SheepBall]": "SheepBall",
        "ホルス  [FireKirin]": "FireKirin",
    }
    app._character_id_to_label = {
        "sheepball": "モコロン  [SheepBall]",
        "firekirin": "ホルス  [FireKirin]",
    }
    app.skill_editors = {
        "passive_skills": passive,
        "active_skills": active,
        "mastered_skills": mastered,
    }
    app.pal_title_var = _FakeVariable()
    app.pal_id_var = _FakeVariable()
    app.pal_portrait_label = portrait
    app.icon_provider = SimpleNamespace(
        get=lambda character_id, size: (
            requested_icons.append((character_id, size)) or "fire-kirin-image"
        )
    )
    app._capture_current_draft = lambda: captured_drafts.append(True)

    app._select_character_id("FireKirin")

    assert app._widget_text("character_id") == "FireKirin"
    assert app.field_vars["character_id"].get() == "ホルス  [FireKirin]"
    assert app.pal_title_var.get() == "ホルス"
    assert app.pal_id_var.get() == "ホルス  •  FireKirin"
    assert requested_icons == [("FireKirin", "list")]
    assert portrait.options == {"image": "fire-kirin-image", "text": ""}
    assert captured_drafts == [True]
    for picker in (passive, active, mastered):
        assert picker.catalog_calls == [
            (catalog, "FireKirin", ("EPalWazaID::FireBall",))
        ]


def test_picker_selection_creates_draft_and_apply_current_tracks_character_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target_uid = "01234567000000000000000000000000"
    instance_id = "11111111111111111111111111111111"
    catalog = GameDataCatalog(
        character_ids=frozenset({"SheepBall", "FireKirin"}),
        passive_skill_ids=frozenset(),
        active_skill_ids=frozenset(),
        character_names={"SheepBall": "モコロン", "FireKirin": "ホルス"},
    )
    raw = {
        "CharacterID": {
            "id": None,
            "type": "NameProperty",
            "value": "SheepBall",
        },
        "OwnerPlayerUId": {
            "id": None,
            "type": "StructProperty",
            "struct_type": "Guid",
            "value": target_uid,
        },
    }
    record = SimpleNamespace(
        pal_instance_id=instance_id,
        instance_id=instance_id,
        owner_uid=target_uid,
        container_id="CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC",
        slot_index=0,
        location="PalBox",
        readonly=False,
        confidence="high",
        match_reason="owner_uid+player_container",
        source_path=".worldSaveData.CharacterSaveParameterMap.value[0]",
        save_parameter=raw,
    )
    session = SaveSession(
        level_path=Path("Level.sav"),
        target_uid=target_uid,
        config=ToolConfig(),
        catalog=catalog,
        level=None,  # type: ignore[arg-type]
        player=None,
        records=[record],
        opening_backup=None,
        server_status=safety.ServerProcessStatus(False),
        baseline_gvas_roundtrip_identical=True,
        catalog_audit=SimpleNamespace(ok=True),
    )
    session.capture_baseline()
    monkeypatch.setattr(SaveSession, "refresh_records", lambda self: self.records)

    app = object.__new__(gui.UIDPalEditorApp)
    app.session = session
    app._detail_record = record
    app._form_snapshot = editing.snapshot_pal(record, catalog)
    app._form_baseline_text = {"character_id": "SheepBall"}
    app._drafts = {}
    app.numeric_editors = {}
    app.skill_editors = {}
    app.field_texts = {}
    app.field_vars = {
        "character_id": _FakeVariable("モコロン  [SheepBall]")
    }
    app.field_widgets = {"character_id": _FakeStateWidget("readonly")}
    app._character_label_to_id = {
        "モコロン  [SheepBall]": "SheepBall",
        "ホルス  [FireKirin]": "FireKirin",
    }
    app._character_id_to_label = {
        "sheepball": "モコロン  [SheepBall]",
        "firekirin": "ホルス  [FireKirin]",
    }
    app._widget_is_enabled = lambda field: field == "character_id"
    app._refresh_character_preview = lambda: None
    app._require_loaded_selection = lambda _action: True
    app._session_inspection_only = lambda: False
    app._populate_tree = lambda **_kwargs: None
    app._log = lambda *_args: None

    app._select_character_id("FireKirin")

    assert app._drafts[instance_id]["character_id"] == "FireKirin"
    assert raw["CharacterID"]["value"] == "SheepBall"

    app._apply_current()

    assert raw["CharacterID"]["value"] == "FireKirin"
    assert app._drafts == {}
    assert session.changes() == [
        {
            "pal_instance_id": instance_id,
            "character_id": "FireKirin",
            "field": "character_id",
            "before": "SheepBall",
            "after": "FireKirin",
        }
    ]


def test_fill_detail_skill_search_draft_and_apply_updates_equip_and_mastered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover the GUI form -> draft -> editing backend skill-addition path."""

    target_uid = "01234567000000000000000000000000"
    instance_id = "11111111111111111111111111111111"
    catalog = GameDataCatalog(
        character_ids=frozenset({"SheepBall"}),
        passive_skill_ids=frozenset({"Runner"}),
        active_skill_ids=frozenset({"FireBall", "PowerShot"}),
        character_names={"SheepBall": "モコロン"},
        active_skill_names={
            "FireBall": "ファイアーショット",
            "PowerShot": "パワーショット",
        },
        learnsets={
            "SheepBall": (
                {"WazaID": "EPalWazaID::FireBall", "source": "levelup"},
                {"WazaID": "EPalWazaID::PowerShot", "source": "levelup"},
            )
        },
    )

    def array_property(array_type: str, values: list[str]) -> dict[str, Any]:
        return {
            "id": None,
            "type": "ArrayProperty",
            "array_type": array_type,
            "value": {"values": values},
        }

    raw = {
        "CharacterID": {
            "id": None,
            "type": "NameProperty",
            "value": "SheepBall",
        },
        "OwnerPlayerUId": {
            "id": None,
            "type": "StructProperty",
            "struct_type": "Guid",
            "value": target_uid,
        },
        "PassiveSkillList": array_property("NameProperty", ["FuturePassive"]),
        "EquipWaza": array_property(
            "EnumProperty",
            ["EPalWazaID::FutureInnate", "EPalWazaID::FireBall"],
        ),
        "MasteredWaza": array_property(
            "EnumProperty", ["FutureNamespace::LegacyMastered"]
        ),
        "FutureScalar": {
            "id": None,
            "type": "Int64Property",
            "value": 9_876_543_210,
        },
    }
    record = SimpleNamespace(
        pal_instance_id=instance_id,
        instance_id=instance_id,
        owner_uid=target_uid,
        container_id="CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC",
        slot_index=0,
        location="PalBox",
        readonly=False,
        confidence="high",
        match_reason="owner_uid+player_container",
        source_path=".worldSaveData.CharacterSaveParameterMap.value[0]",
        save_parameter=raw,
    )
    session = SaveSession(
        level_path=Path("Level.sav"),
        target_uid=target_uid,
        config=ToolConfig(),
        catalog=catalog,
        level=None,  # type: ignore[arg-type]
        player=None,
        records=[record],
        opening_backup=None,
        server_status=safety.ServerProcessStatus(False),
        baseline_gvas_roundtrip_identical=True,
        catalog_audit=SimpleNamespace(ok=True),
    )
    session.capture_baseline()
    monkeypatch.setattr(SaveSession, "refresh_records", lambda self: self.records)

    class FakeRawText:
        def __init__(self) -> None:
            self.value = ""

        def configure(self, **_kwargs: Any) -> None:
            return None

        def delete(self, *_args: Any) -> None:
            self.value = ""

        def insert(self, _index: str, value: str) -> None:
            self.value = value

    app = object.__new__(gui.UIDPalEditorApp)
    app.root = object()
    app.session = session
    app._drafts = {}
    app._busy = False
    app._legacy_locked_numeric_fields = set()
    app.numeric_editors = {}
    app.field_texts = {}
    app.field_vars = {}
    app.field_widgets = {}
    app.pal_title_var = _FakeVariable()
    app.pal_id_var = _FakeVariable()
    app.pal_summary_var = _FakeVariable()
    app.mode_var = _FakeVariable()
    app.icon_provider = SimpleNamespace(get=lambda *_args, **_kwargs: None)
    app.pal_portrait_label = _FakePortrait()
    app.apply_button = _FakeButton()
    app.duplicate_button = _FakeButton()
    app.character_change_button = _FakeButton()
    app.raw_text = FakeRawText()
    app.readonly_vars = {
        name: _FakeVariable()
        for name in (
            "owner_uid",
            "instance_id",
            "container_id",
            "slot_index",
            "owned_time",
            "special_passives",
            "catalog_names",
            "partner_skill",
            "elements",
            "base_work",
            "added_work",
            "passive_work",
            "work_exact",
            "learnset",
            "derived_stats",
            "location",
            "ownership",
        )
    }
    passive = _FakeSkillPicker()
    active = _FakeSkillPicker()
    mastered = _FakeSkillPicker()
    app.skill_editors = {
        "passive_skills": passive,
        "active_skills": active,
        "mastered_skills": mastered,
    }
    form_values: dict[str, str] = {}
    enabled: dict[str, bool] = {}

    def set_widget_text(field: str, value: str) -> None:
        if field in app.skill_editors:
            app.skill_editors[field].set_ids(gui._parse_field(field, value))
        else:
            form_values[field] = value

    def widget_text(field: str) -> str:
        if field in app.skill_editors:
            return "\n".join(app.skill_editors[field].get_ids())
        return form_values.get(field, "")

    def set_widget_enabled(field: str, value: bool) -> None:
        enabled[field] = bool(value)
        if field in app.skill_editors:
            app.skill_editors[field].set_enabled(value)

    app._set_widget_text = set_widget_text
    app._widget_text = widget_text
    app._set_widget_enabled = set_widget_enabled
    app._widget_is_enabled = lambda field: enabled.get(field, False)
    app._configure_numeric_bounds = lambda *_args, **_kwargs: None
    app._configure_character_options = lambda *_args, **_kwargs: None
    app._require_loaded_selection = lambda _action: True
    app._populate_tree = lambda **_kwargs: None
    app._log = lambda *_args: None
    app._show_exception = lambda title, exc: pytest.fail(f"{title}: {exc}")

    passive_wrapper = raw["PassiveSkillList"]
    future_scalar_before = deepcopy(raw["FutureScalar"])
    app._fill_detail(record)

    assert active.get_ids() == [
        "EPalWazaID::FutureInnate",
        "EPalWazaID::FireBall",
    ]
    matches = filter_skill_options(
        build_skill_options(
            catalog,
            "active_skills",
            character_id="SheepBall",
            mastered_ids=mastered.get_ids(),
        ),
        "PowerShot",
    )
    assert [option.save_id for option in matches] == ["EPalWazaID::PowerShot"]
    active.set_ids([*active.get_ids(), matches[0].save_id])

    app._capture_current_draft()
    assert app._drafts[instance_id]["active_skills"].endswith(
        "EPalWazaID::PowerShot"
    )
    app._apply_current()

    assert raw["EquipWaza"]["value"]["values"] == [
        "EPalWazaID::FutureInnate",
        "EPalWazaID::FireBall",
        "EPalWazaID::PowerShot",
    ]
    assert raw["MasteredWaza"]["value"]["values"] == [
        "FutureNamespace::LegacyMastered",
        "EPalWazaID::PowerShot",
    ]
    assert raw["PassiveSkillList"] is passive_wrapper
    assert raw["PassiveSkillList"]["value"]["values"] == ["FuturePassive"]
    assert raw["FutureScalar"] == future_scalar_before
    assert app._drafts == {}
    assert {change["field"] for change in session.changes()} == {
        "active_skills",
        "mastered_skills",
    }


def test_paledit_style_widgets_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build the GUI without loading a save and verify its visible UI contract."""

    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")

    root.withdraw()
    monkeypatch.setattr(gui, "find_palserver_root", lambda _start: None)
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_refresh_worlds",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_apply_windows_theme",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_poll_windows_theme",
        lambda self, *args, **kwargs: None,
    )

    try:
        app = gui.UIDPalEditorApp(root)
        root.update_idletasks()

        assert "パルワールド" in root.title()
        assert app.load_button.cget("text") == "セーブを読み込む"
        assert app.backup_button.cget("text") == "バックアップを作成"
        assert app.save_button.cget("text") == "変更を保存"
        assert app.duplicate_button.cget("text") == "パルを複製"
        assert str(app.duplicate_button.cget("state")) == "disabled"
        assert app.character_change_button.cget("text") == "パルの種類を変更…"
        assert str(app.character_change_button.cget("state")) == "disabled"
        character_widget = app.field_widgets["character_id"]
        assert character_widget.winfo_class() == "TEntry"
        character_labels = [
            widget
            for widget in _layout_widgets(app.detail_card)
            if widget.winfo_class() == "TLabel"
            and "キャラクターID / パルID" in str(widget.cget("text"))
        ]
        assert len(character_labels) == 1
        character_label = character_labels[0]
        assert "一覧" in str(character_label.cget("text"))
        assert str(character_widget.cget("cursor")) == "hand2"
        assert str(character_label.cget("cursor")) == "hand2"
        assert character_widget.bind("<Button-1>")
        assert character_widget.bind("<Return>")
        assert character_widget.bind("<space>")
        assert character_label.bind("<Button-1>")
        app._set_widget_enabled("character_id", True)
        assert str(character_widget.cget("state")) == "readonly"
        app._set_widget_enabled("character_id", False)
        assert str(character_widget.cget("state")) == "disabled"
        assert len(app.numeric_editors) == 18
        for editor in app.numeric_editors.values():
            assert editor.winfo_manager() == "grid"
            assert int(editor.grid_info()["column"]) == 1
        assert "tree" in str(app.tree.cget("show"))
        assert app.tree.heading("#0")["text"] == "アイコン"
        assert int(app.tree.column("#0", "width")) >= 96
        assert int(float(app.style.lookup("Treeview", "rowheight"))) >= 72
        assert int(app.tree.cget("height")) > 0

        assert app.search_entry.cget("textvariable") == str(app.search_var)
        assert app.location_filter_combo.cget("textvariable") == str(
            app.location_filter_var
        )
        location_values = tuple(app.location_filter_combo.cget("values"))
        assert location_values[0] == "すべて"
        assert {"手持ち", "パルボックス", "拠点配置"}.issubset(location_values)

        tab_names = tuple(
            app.detail_notebook.tab(tab_id, "text")
            for tab_id in app.detail_notebook.tabs()
        )
        assert tab_names == ("基本", "スキル", "個体値・強化", "作業・詳細")

        visible_headings = {
            app.tree.heading(column)["text"]
            for column in app.tree.cget("columns")
        }
        assert {"パル名 / ニックネーム", "レベル", "所在"}.issubset(
            visible_headings
        )
    finally:
        root.destroy()


@pytest.mark.parametrize(
    "screen_width,screen_height",
    ((640, 480), (800, 600), (1366, 768), (1920, 1080)),
)
def test_initial_window_geometry_stays_inside_common_windows_screens(
    screen_width: int,
    screen_height: int,
) -> None:
    width, height, x, y = _parse_geometry(
        gui._initial_window_geometry(screen_width, screen_height)
    )

    assert 0 < width <= screen_width
    assert 0 < height <= screen_height
    assert x >= 0
    assert y >= 0
    assert x + width <= screen_width
    assert y + height <= screen_height
    assert abs((screen_width - width) / 2 - x) <= 1
    assert abs((screen_height - height) / 2 - y) <= 1


def _layout_widgets(widget: Any):
    for child in widget.winfo_children():
        yield child
        yield from _layout_widgets(child)


def _layout_text_is_visible(widget: Any) -> bool:
    """Accept either natural-width text or a usable wrapping layout."""

    if widget.winfo_width() + 1 >= widget.winfo_reqwidth():
        return True
    try:
        wraplength = int(float(widget.cget("wraplength") or 0))
    except (AttributeError, TypeError, ValueError):
        return False
    return 0 < wraplength <= widget.winfo_width()


def test_high_dpi_controls_text_and_rounded_surface_integrity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard against compressed Japanese text and card-colour cut-outs."""

    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")
    root.withdraw()
    root.tk.call("tk", "scaling", 2.0)
    monkeypatch.setattr(gui, "find_palserver_root", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_refresh_worlds",
        lambda *_args, **_kwargs: None,
    )

    try:
        app = gui.UIDPalEditorApp(root)
        root.geometry("1120x720+0+0")
        root.deiconify()
        app.status_var.set(
            "ワールドを選択しました。プレイヤーセーブを290件検出しました。"
            "［ユーザー情報を読み込む］またはユーザーを選択してから、"
            "［セーブを読み込む］をクリックしてください。"
        )
        root.update_idletasks()
        root.update()

        toolbar_buttons = (
            app.load_button,
            app.backup_button,
            app.export_button,
            app.import_button,
            app.save_button,
            app.diff_button,
            app.log_toggle_button,
        )
        assert all(button.winfo_ismapped() for button in toolbar_buttons)
        assert all(
            button.winfo_width() + 1 >= button.winfo_reqwidth()
            for button in toolbar_buttons
        )
        status_labels = [
            widget
            for widget in _layout_widgets(app.actions_card)
            if widget.winfo_class() == "TLabel"
            and str(widget.cget("textvariable")) == str(app.status_var)
        ]
        assert len(status_labels) == 1
        assert _layout_text_is_visible(status_labels[0])

        detail_buttons = (
            app.apply_button,
            app.duplicate_button,
            app.character_change_button,
        )
        assert all(button.winfo_ismapped() for button in detail_buttons)
        assert all(
            button.winfo_width() + 1 >= button.winfo_reqwidth()
            for button in detail_buttons
        )
        assert app.main_pane.winfo_height() >= 180
        header_requested = app.header_content.winfo_reqheight()
        header_height = app.header_canvas.winfo_height()
        assert header_height <= header_requested
        if header_requested > header_height:
            assert app.header_scrollbar.winfo_ismapped()
        detail_scrollregion = tuple(
            int(float(value))
            for value in str(app.detail_outer_canvas.cget("scrollregion")).split()
        )
        assert detail_scrollregion[3] >= app.detail_outer_canvas.winfo_height()
        for card in (
            app.source_card,
            app.actions_card,
            app.table_card,
            app.detail_card,
            app.hero_card,
        ):
            left, top, right, bottom = card.bbox(card._window)
            assert 0 <= left <= right <= card.winfo_width()
            assert 0 <= top <= bottom <= card.winfo_height()
        footer_text = (
            "編集内容はまずメモリ上に適用されます。"
            "Level.savへの書き込みは［変更を保存］で実行します。"
        )
        footer_notes = [
            widget
            for widget in _layout_widgets(app.detail_card)
            if widget.winfo_class() == "TLabel"
            and str(widget.cget("text")) == footer_text
        ]
        assert len(footer_notes) == 1
        assert _layout_text_is_visible(footer_notes[0])
        for field in ("attack", "defense", "work_speed"):
            assert _layout_text_is_visible(app.numeric_editors[field].range_label)

        palette = app._theme_palette
        assert palette is not None
        style = gui.ttk.Style(root)
        mismatches = []
        for widget in _layout_widgets(app.source_card):
            if widget.winfo_class() not in {"TFrame", "TLabel"}:
                continue
            style_name = str(widget.cget("style") or widget.winfo_class())
            background = str(style.lookup(style_name, "background"))
            if background.casefold() != palette.surface.casefold():
                mismatches.append((widget.winfo_class(), style_name, background))
        assert not mismatches
    finally:
        callback = getattr(locals().get("app"), "_theme_after_id", None)
        if callback:
            try:
                root.after_cancel(callback)
            except tk.TclError:
                pass
        root.destroy()


def _pane_widget(root: Any, pane_name: str) -> Any:
    return root.nametowidget(str(pane_name))


def _tab_content(root: Any, app: gui.UIDPalEditorApp, tab_name: str) -> tuple[Any, Any]:
    tab_id = next(
        tab_id
        for tab_id in app.detail_notebook.tabs()
        if app.detail_notebook.tab(tab_id, "text") == tab_name
    )
    app.detail_notebook.select(tab_id)
    root.update()
    shell = root.nametowidget(str(tab_id))
    canvas = next(child for child in shell.winfo_children() if child.winfo_class() == "Canvas")
    content = next(child for child in canvas.winfo_children() if child.winfo_class() == "TFrame")
    return canvas, content


def test_responsive_layout_widgets_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify responsive sizing with one mapped Tk root to avoid host flakiness."""

    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")

    root.withdraw()
    monkeypatch.setattr(gui, "find_palserver_root", lambda _start: None)
    monkeypatch.setattr(
        gui,
        "_initial_window_geometry",
        lambda _width, _height: "1680x972+10000+10000",
    )
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_refresh_worlds",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_apply_windows_theme",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        gui.UIDPalEditorApp,
        "_poll_windows_theme",
        lambda self, *args, **kwargs: None,
    )

    try:
        app = gui.UIDPalEditorApp(root)
        root.deiconify()
        root.update()
        if root.winfo_width() < 1200:
            pytest.skip("実寸レイアウトを確認できる幅でTkウィンドウを作成できません")

        pane_width = app.main_pane.winfo_width()
        pane_names = app.main_pane.panes()
        assert len(pane_names) == 2
        right_pane = _pane_widget(root, pane_names[1])
        right_ratio = right_pane.winfo_width() / pane_width

        assert app._initial_sash_set is True
        assert app.main_pane.sashpos(0) / pane_width == pytest.approx(
            gui.INITIAL_LIST_PANE_RATIO,
            abs=0.03,
        )
        assert right_ratio >= 0.40
        assert int(app.tree.cget("height")) == 7

        canvas, content = _tab_content(root, app, "作業・詳細")
        label_column = content.grid_columnconfigure(0)
        value_column = content.grid_columnconfigure(1)
        assert gui.DETAIL_FORM_MIN_WIDTH >= (
            gui.DETAIL_LABEL_MIN_WIDTH + gui.DETAIL_VALUE_MIN_WIDTH
        )
        assert int(label_column["minsize"]) == gui.DETAIL_LABEL_MIN_WIDTH
        assert int(value_column["minsize"]) == gui.DETAIL_VALUE_MIN_WIDTH
        assert content.winfo_width() >= gui.DETAIL_FORM_MIN_WIDTH
        assert int(float(canvas.itemcget(canvas.find_all()[0], "width"))) >= (
            gui.DETAIL_FORM_MIN_WIDTH
        )
        assert str(app.raw_text.cget("xscrollcommand"))
        assert str(app.raw_text.cget("yscrollcommand"))
        work_editor = app.work_suitability_editor
        assert work_editor is not None
        assert tuple(work_editor._spinboxes) == tuple(
            work_id for work_id, _label in gui.WORK_SUITABILITY_DEFINITIONS
        )
        assert len(work_editor._spinboxes) == 13
        assert all(
            tuple(spinbox.cget("values")) == tuple(str(rank) for rank in range(11))
            for spinbox in work_editor._spinboxes.values()
        )

        assert app._source_details_visible is False
        assert app._log_visible is False
        assert not app.source_advanced.winfo_ismapped()
        assert not app.log_frame.winfo_ismapped()
        assert app.source_details_button.cget("text") == "詳細設定を表示"
        assert app.log_toggle_button.cget("text") == "ログを表示"

        app._toggle_source_details()
        app._toggle_log()
        root.update()
        assert app.source_advanced.winfo_ismapped()
        assert app.log_frame.winfo_ismapped()
        assert app.source_details_button.cget("text") == "詳細設定を隠す"
        assert app.log_toggle_button.cget("text") == "ログを隠す"

        app._toggle_source_details()
        app._toggle_log()
        root.update()
        assert not app.source_advanced.winfo_ismapped()
        assert not app.log_frame.winfo_ismapped()

        wide_wrap = int(float(app.pal_summary_label.cget("wraplength")))
        assert wide_wrap == max(1, app.pal_summary_label.winfo_width() - 4)
        assert int(float(app.mode_label.cget("wraplength"))) == wide_wrap

        pane_width = app.main_pane.winfo_width()
        app.main_pane.sashpos(0, pane_width - 540)
        root.update()
        narrow_wrap = int(float(app.pal_summary_label.cget("wraplength")))
        assert narrow_wrap == max(1, app.pal_summary_label.winfo_width() - 4)
        assert int(float(app.mode_label.cget("wraplength"))) == narrow_wrap
        assert narrow_wrap < wide_wrap
    finally:
        root.destroy()


_USER_INFO_UID = "01234567000000000000000000000000"


def _user_info_player(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "uid": _USER_INFO_UID,
        "name": "Rei",
        "level": 78,
        "platform": "Steam",
        "guild_name": None,
        "steam_id64": None,
        "account_id": None,
        "account_id_type": None,
        "player_save_uid_matches": True,
        "identity_warnings": (),
        "missing_player_save": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_player_display_label_contains_name_level_platform_and_short_uid() -> None:
    label = gui.UIDPalEditorApp._player_display_label(_user_info_player())

    assert label == "Rei — Lv.78 — Steam — UID01234567…"


def test_player_information_text_shows_full_uid_and_explicit_steam_id() -> None:
    steam_id = "76561198012345678"

    text = gui.UIDPalEditorApp._player_information_text(
        _user_info_player(steam_id64=steam_id)
    )

    assert f"プレイヤーUID: UID{_USER_INFO_UID}" in text
    assert f"SteamID64: {steam_id}" in text
    assert "SteamID64: セーブ内に記録なし" not in text


def test_player_information_text_marks_missing_steam_id_explicitly() -> None:
    text = gui.UIDPalEditorApp._player_information_text(_user_info_player())

    assert f"プレイヤーUID: UID{_USER_INFO_UID}" in text
    assert "SteamID64: セーブ内に記録なし" in text


def test_player_information_text_shows_psn_account_id() -> None:
    account_id = "3494465378151584608"

    text = gui.UIDPalEditorApp._player_information_text(
        _user_info_player(
            platform="PlayStation 5",
            account_id=account_id,
            account_id_type="PsnAccountId",
        )
    )

    assert f"PSNアカウントID: {account_id}" in text
    assert "SteamID64: セーブ内に記録なし" in text


def test_read_player_names_uses_backup_snapshot_and_excludes_missing_saves(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    live_level = tmp_path / "live-world" / "Level.sav"
    backup_folder = tmp_path / "tool_backups" / "2026-07-14_12-34-56"
    backup_level = backup_folder / "Level.sav"
    decoded = SimpleNamespace(
        save_format="PLM",
        compressed_size=123,
        decompressed_size=456,
    )
    retained = _user_info_player(name="Rei")
    missing = _user_info_player(
        uid="11111111000000000000000000000000",
        name="Levelだけのユーザー",
        missing_player_save=True,
    )
    enriched = _user_info_player(name="Rei", platform="Steam")
    calls: dict[str, Any] = {}

    def fake_create_backup(path: Path) -> Path:
        calls["create_backup"] = path
        return backup_folder

    def fake_decode_save(path: Path) -> Any:
        calls.setdefault("decode_save", []).append(path)
        return decoded

    def fake_discover_players(level_data: Any, folder: Path) -> list[Any]:
        calls["discover_players"] = (level_data, folder)
        return [retained, missing]

    def fake_enrich_players(
        players: list[Any],
        folder: Path,
        decoder: Any,
    ) -> list[Any]:
        calls["enrich_players"] = (players, folder, decoder)
        return [enriched]

    monkeypatch.setattr(gui, "create_backup", fake_create_backup)
    monkeypatch.setattr(gui, "decode_save", fake_decode_save)
    monkeypatch.setattr(gui, "discover_players", fake_discover_players)
    monkeypatch.setattr(gui, "enrich_players_from_backup", fake_enrich_players)

    app = object.__new__(gui.UIDPalEditorApp)
    app.root = object()
    app.uid_var = SimpleNamespace(get=lambda: f"UID{_USER_INFO_UID}")
    status_messages: list[str] = []
    app.status_var = SimpleNamespace(set=status_messages.append)
    app._selected_level_path = lambda: live_level
    busy_calls: list[tuple[bool, str | None]] = []
    app._set_busy = lambda value, message=None: busy_calls.append((value, message))
    logs: list[str] = []
    app._log = logs.append
    populated: list[tuple[list[Any], str | None, bool]] = []
    app._populate_player_selector = lambda players, **kwargs: populated.append(
        (list(players), kwargs.get("preferred_uid"), kwargs["clear_uid_when_empty"])
    )
    app._show_exception = lambda *args, **kwargs: pytest.fail(
        f"例外処理へ進みました: {args!r} {kwargs!r}"
    )

    app._read_player_names()

    assert calls["create_backup"] == live_level
    assert calls["decode_save"] == [backup_level]
    assert calls["discover_players"] == (decoded, backup_folder)
    assert calls["enrich_players"] == (
        [retained],
        backup_folder,
        fake_decode_save,
    )
    assert populated == [([enriched], f"UID{_USER_INFO_UID}", True)]
    assert busy_calls[0][0] is True
    assert busy_calls[-1] == (False, None)
    assert any(str(backup_folder) in message for message in logs)
    assert not any(str(live_level) in str(path) for path in calls["decode_save"])

NUMERIC_FIELDS = {
    field
    for field, kind in gui.FIELD_KINDS.items()
    if kind in {"int", "number"}
}


def test_work_suitability_gui_exposes_complete_build_roster_with_game_cap() -> None:
    ids = tuple(work_id for work_id, _label in gui.WORK_SUITABILITY_DEFINITIONS)
    assert ids == (
        "EmitFlame",
        "Watering",
        "Seeding",
        "GenerateElectricity",
        "Handcraft",
        "Collection",
        "Deforest",
        "Mining",
        "OilExtraction",
        "ProductMedicine",
        "Cool",
        "Transport",
        "MonsterFarm",
    )
    assert len(ids) == len(set(ids)) == 13
    assert gui.WORK_SUITABILITY_MAX_RANK == 10


def _config() -> ToolConfig:
    return ToolConfig(
        max_level=79,
        max_iv=87,
        max_soul_rank=12,
        max_condensation_rank=4,
        max_work_suitability_rank=9,
        max_friendship_points=123_456,
        max_exp=1_234_567_890_123,
        max_hp=9_876_543_210_123,
    )


EXPECTED_BOUNDS: dict[str, tuple[int, int, bool, Decimal]] = {
    "level": (1, 79, True, Decimal(1)),
    "exp": (0, 1_234_567_890_123, True, Decimal(1)),
    "hp": (0, 9_876_543_210_123, False, Decimal("0.001")),
    "max_hp": (0, 9_876_543_210_123, False, Decimal("0.001")),
    "attack": (0, gui.SIGNED_INT64_MAX, False, Decimal("0.001")),
    "defense": (0, gui.SIGNED_INT64_MAX, False, Decimal("0.001")),
    "work_speed": (0, gui.SIGNED_INT64_MAX, False, Decimal("0.001")),
    "friendship_points": (0, 123_456, True, Decimal(1)),
    "favorite_index": (0, 3, True, Decimal(1)),
    "hp_iv": (0, 87, True, Decimal(1)),
    "melee_iv": (0, 87, True, Decimal(1)),
    "attack_iv": (0, 87, True, Decimal(1)),
    "defense_iv": (0, 87, True, Decimal(1)),
    "condensation_rank": (1, 4, True, Decimal(1)),
    "soul_hp": (0, 12, True, Decimal(1)),
    "soul_attack": (0, 12, True, Decimal(1)),
    "soul_defense": (0, 12, True, Decimal(1)),
    "soul_work_speed": (0, 12, True, Decimal(1)),
}


def test_every_numeric_gui_field_has_an_explicit_backend_matching_range() -> None:
    assert NUMERIC_FIELDS == set(EXPECTED_BOUNDS)

    config = _config()
    for field, expected in EXPECTED_BOUNDS.items():
        bounds = gui._numeric_bounds_for(field, config)
        minimum, maximum, integer, resolution = expected
        assert bounds.minimum == Decimal(minimum), field
        assert bounds.maximum == Decimal(maximum), field
        assert bounds.integer is integer, field
        assert bounds.resolution == resolution, field


WRITABLE_NUMERIC_FIELDS = sorted(
    set(EXPECTED_BOUNDS) - set(gui.DERIVED_READONLY_FIELDS)
)


@pytest.mark.parametrize("field", WRITABLE_NUMERIC_FIELDS)
def test_gui_range_endpoints_parse_and_pass_backend_validation(field: str) -> None:
    """Exercise the actual editor text -> GUI parser -> backend boundary."""

    config = _config()
    bounds = gui._numeric_bounds_for(field, config)
    for endpoint in (bounds.minimum, bounds.maximum):
        displayed = bounds.format(endpoint)
        parsed = gui._parse_field(field, displayed)
        validated = editing._validate_patch_values(
            {field: parsed},
            config,
            SimpleNamespace(),
            current_raw={},
        )
        assert validated[field] == parsed


@pytest.mark.parametrize("field", sorted(gui.DERIVED_READONLY_FIELDS))
def test_game_derived_numeric_fields_reject_direct_edits(field: str) -> None:
    with pytest.raises(editing.PalValidationError, match="直接編集できません"):
        editing._validate_patch_values(
            {field: 1},
            _config(),
            SimpleNamespace(),
            current_raw={},
        )


@pytest.mark.parametrize("field", sorted(EXPECTED_BOUNDS))
def test_backend_rejects_values_immediately_outside_each_gui_range(field: str) -> None:
    config = _config()
    bounds = gui._numeric_bounds_for(field, config)
    below = int(bounds.minimum) - 1
    above = int(bounds.maximum) + 1

    for invalid in (below, above):
        with pytest.raises(editing.PalValidationError):
            editing._validate_patch_values(
                {field: invalid},
                config,
                SimpleNamespace(),
                current_raw={},
            )


@pytest.mark.parametrize(
    "field",
    ("hp", "max_hp", "attack", "defense", "work_speed"),
)
def test_decimal_canonical_baseline_is_not_emitted_as_a_change(field: str) -> None:
    config = _config()
    snapshot = {field: 123.4}
    canonical = gui._canonical_numeric_display(field, snapshot[field], config)
    assert canonical == "123.400"

    app = object.__new__(gui.UIDPalEditorApp)
    app.session = SimpleNamespace(config=config)
    app.numeric_editors = {field: object()}
    app._field_exists = lambda _record, candidate, _snapshot: candidate == field

    patch = app._patch_from_text(object(), {field: canonical}, snapshot)
    assert patch == {}


def test_canonical_decimal_widget_text_does_not_create_a_draft() -> None:
    app = object.__new__(gui.UIDPalEditorApp)
    app._detail_record = SimpleNamespace(readonly=False, instance_id="PAL-1")
    app._form_snapshot = {
        "readonly": False,
        "instance_id": "PAL-1",
        "hp": 123.4,
    }
    app._form_baseline_text = {"hp": "123.400"}
    app._drafts = {}
    app._widget_is_enabled = lambda field: field == "hp"
    app._widget_text = lambda field: "123.400" if field == "hp" else ""

    app._capture_current_draft()

    assert app._drafts == {}


class _FakeNumericEditor:
    def __init__(self) -> None:
        self.configured: dict[str, Any] = {}
        self.enabled = True
        self.text = ""

    def configure_bounds(self, **kwargs: Any) -> None:
        self.configured = kwargs

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def is_enabled(self) -> bool:
        return self.enabled

    def set_text(self, value: str) -> None:
        self.text = value

    def get_text(self) -> str:
        return self.text


def _limits_catalog() -> GameDataCatalog:
    totals = {level: (level - 1) * (level - 1) * 10 for level in range(1, 11)}
    return GameDataCatalog(
        character_ids=frozenset({"SheepBall"}),
        passive_skill_ids=frozenset(),
        active_skill_ids=frozenset(),
        character_metadata={
            "SheepBall": {
                "stats": {
                    "hp": 100,
                    "shot_attack": 100,
                    "defense": 100,
                    "craft_speed": 100,
                },
                "scaling": {"hp": 100, "attack": 100, "defense": 100},
            }
        },
        passive_skill_metadata={},
        manifest={"max_level": 10},
        pal_exp_totals=totals,
    )


def _limits_snapshot(level: int) -> dict[str, Any]:
    return {
        "character_id": "SheepBall",
        "level": level,
        "exp": (level - 1) * (level - 1) * 10,
        "hp": 12.5,
        "hp_iv": 10,
        "attack_iv": 20,
        "defense_iv": 30,
        "condensation_rank": 1,
        "soul_hp": 0,
        "soul_attack": 0,
        "soul_defense": 0,
        "soul_work_speed": 0,
        "friendship_points": 0,
        "awakening": False,
        "passive_skills": [],
    }


def test_numeric_bounds_use_level_exp_range_and_per_pal_calculated_hp() -> None:
    catalog = _limits_catalog()
    snapshot = _limits_snapshot(5)
    editors = {
        field: _FakeNumericEditor()
        for field in ("level", "exp", "hp", *gui.DERIVED_READONLY_FIELDS)
    }
    app = object.__new__(gui.UIDPalEditorApp)
    app.session = SimpleNamespace(catalog=catalog)
    app.numeric_editors = editors
    app._legacy_locked_numeric_fields = set()

    app._configure_numeric_bounds(ToolConfig(max_level=10, max_exp=500), snapshot)

    calculated = gui.calculate_pal_derived_stats(snapshot, catalog)
    assert editors["level"].configured["maximum"] == 8
    assert editors["exp"].configured["minimum"] == 160
    assert editors["exp"].configured["maximum"] == 249
    assert editors["hp"].configured["maximum"] == calculated["max_hp"]
    for field in gui.DERIVED_READONLY_FIELDS:
        assert editors[field].configured["maximum"] == calculated[field]
        assert editors[field].configured["integer"] is True


class _ClampingNumericEditor(_FakeNumericEditor):
    def configure_bounds(self, **kwargs: Any) -> None:
        super().configure_bounds(**kwargs)
        if not self.text:
            return
        value = Decimal(self.text)
        minimum = Decimal(str(kwargs.get("minimum", value)))
        maximum = Decimal(str(kwargs.get("maximum", value)))
        value = min(maximum, max(minimum, value))
        integer = bool(kwargs.get("integer", False))
        self.text = str(int(value)) if integer else f"{value:.3f}"


def test_live_level_preview_recalculates_and_clamps_draft_hp_and_exp() -> None:
    catalog = _limits_catalog()
    original = _limits_snapshot(10)
    high_max = gui.calculate_pal_derived_stats(original, catalog)["max_hp"]
    assert isinstance(high_max, int)

    editors = {
        field: _ClampingNumericEditor()
        for field in ("exp", "hp", *gui.DERIVED_READONLY_FIELDS)
    }
    editors["hp"].text = f"{high_max:.3f}"
    editors["exp"].text = str(original["exp"])
    app = object.__new__(gui.UIDPalEditorApp)
    app.session = SimpleNamespace(catalog=catalog, config=ToolConfig(max_level=10))
    app._detail_record = SimpleNamespace(readonly=False, save_parameter={"Hp": {}})
    app._form_snapshot = original
    app.field_widgets = {"level": object()}
    app.numeric_editors = editors
    app._widget_text = lambda field: "1" if field == "level" else ""
    app._legacy_locked_numeric_fields = set()
    app._baseline_legacy_locked_numeric_fields = set()
    app._refreshing_derived_preview = False
    app._base_mode_text = "編集可能"
    app.mode_var = _FakeVar()
    app.readonly_vars = {"derived_stats": _FakeVar()}
    app._session_inspection_only = lambda: False
    app._field_exists = lambda *_args: True

    app._on_derived_input_changed()

    projected = dict(original, level=1)
    low_max = gui.calculate_pal_derived_stats(projected, catalog)["max_hp"]
    assert editors["hp"].configured["maximum"] == low_max
    assert editors["hp"].text == f"{low_max:.3f}"
    assert editors["exp"].configured == {
        "minimum": 0,
        "maximum": 9,
        "integer": True,
        "resolution": 1,
    }
    assert editors["exp"].text == "9"
    assert "現在HPを新しい最大HP" in app.mode_var.value
    assert "経験値をレベル1" in app.mode_var.value
    assert "最大HP" in app.readonly_vars["derived_stats"].value


def test_legacy_friendship_above_cap_is_preserved_and_locked() -> None:
    config = _config()
    legacy_value = config.max_friendship_points + 50_000
    editor = _FakeNumericEditor()
    app = object.__new__(gui.UIDPalEditorApp)
    app.numeric_editors = {"friendship_points": editor}
    app.skill_editors = {}
    app.field_widgets = {"friendship_points": editor}
    app._legacy_locked_numeric_fields = set()

    app._configure_numeric_bounds(
        config,
        {"friendship_points": legacy_value},
    )

    assert editor.configured["minimum"] == Decimal(0)
    assert editor.configured["maximum"] == legacy_value
    assert app._legacy_locked_numeric_fields == {"friendship_points"}
    assert gui._canonical_numeric_display(
        "friendship_points", legacy_value, config
    ) == str(legacy_value)

    app._set_widget_enabled("friendship_points", True)
    assert editor.enabled is False

    app.session = SimpleNamespace(config=config)
    app._field_exists = lambda *_args: True
    unchanged = app._patch_from_text(
        object(),
        {"friendship_points": str(legacy_value)},
        {"friendship_points": legacy_value},
    )
    assert unchanged == {}


def test_normal_friendship_value_remains_editable() -> None:
    config = _config()
    editor = _FakeNumericEditor()
    app = object.__new__(gui.UIDPalEditorApp)
    app.numeric_editors = {"friendship_points": editor}
    app.skill_editors = {}
    app.field_widgets = {"friendship_points": editor}
    app._legacy_locked_numeric_fields = set()

    app._configure_numeric_bounds(
        config,
        {"friendship_points": config.max_friendship_points},
    )
    app._set_widget_enabled("friendship_points", True)

    assert editor.configured["maximum"] == Decimal(config.max_friendship_points)
    assert not app._legacy_locked_numeric_fields
    assert editor.enabled is True


def test_numeric_readonly_and_clear_keep_empty_text_out_of_editing() -> None:
    editor = _FakeNumericEditor()
    app = object.__new__(gui.UIDPalEditorApp)
    app.numeric_editors = {"level": editor}
    app.skill_editors = {}
    app.field_widgets = {"level": editor}
    app._legacy_locked_numeric_fields = set()

    app._set_widget_text("level", "")
    app._set_widget_enabled("level", False)

    assert app._widget_text("level") == ""
    assert app._widget_is_enabled("level") is False


class _FakeVar:
    def __init__(self) -> None:
        self.value: Any = "unchanged"

    def set(self, value: Any) -> None:
        self.value = value


class _FakeText:
    def __init__(self) -> None:
        self.states: list[str] = []
        self.deleted = False

    def configure(self, *, state: str) -> None:
        self.states.append(state)

    def delete(self, *_args: Any) -> None:
        self.deleted = True


class _FakeWidget:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def configure(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


def test_clear_detail_clears_and_disables_every_editable_field() -> None:
    app = object.__new__(gui.UIDPalEditorApp)
    app._detail_record = object()
    app._form_snapshot = {"level": 10}
    app._form_baseline_text = {"level": "10"}
    app.mode_var = _FakeVar()
    app.pal_title_var = _FakeVar()
    app.pal_id_var = _FakeVar()
    app.pal_summary_var = _FakeVar()
    app._portrait_image = object()
    app.pal_portrait_label = _FakeWidget()
    app.readonly_vars = {"owner_uid": _FakeVar()}
    app.raw_text = _FakeText()
    app.apply_button = _FakeWidget()
    app.duplicate_button = _FakeWidget()
    app.character_change_button = _FakeWidget()
    cleared: list[tuple[str, str]] = []
    disabled: list[tuple[str, bool]] = []
    app._set_widget_text = lambda field, value: cleared.append((field, value))
    app._set_widget_enabled = lambda field, enabled: disabled.append(
        (field, enabled)
    )

    app._clear_detail()

    assert set(cleared) == {(field, "") for field in gui.FIELD_KINDS}
    assert set(disabled) == {(field, False) for field in gui.FIELD_KINDS}
    assert app._detail_record is None
    assert app._form_snapshot == {}
    assert app._form_baseline_text == {}
    assert app.readonly_vars["owner_uid"].value == ""
    assert app.raw_text.deleted is True
    assert app.raw_text.states == ["normal", "disabled"]


def test_readonly_record_never_captures_numeric_draft() -> None:
    app = object.__new__(gui.UIDPalEditorApp)
    app._detail_record = SimpleNamespace(readonly=True, instance_id="PAL-1")
    app._form_snapshot = {"readonly": True, "instance_id": "PAL-1"}
    app._form_baseline_text = {"level": "10"}
    app._drafts = {}
    app._widget_text = lambda _field: pytest.fail(
        "読取専用レコードの入力値を読み取ってはいけません"
    )

    app._capture_current_draft()

    assert app._drafts == {}


def test_wpf_xaml_files_are_well_formed_and_do_not_restore_page_scrolling():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    for name in (
        "App.xaml",
        "MainWindow.xaml",
        "PalPickerWindow.xaml",
        "SkillPickerWindow.xaml",
        "DuplicateCountWindow.xaml",
    ):
        source = (wpf / name).read_text(encoding="utf-8")
        ET.fromstring(source)
        if name == "App.xaml":
            # The themed ComboBox popup needs its own bounded item scroller;
            # this is not a page-level layout ScrollViewer.
            assert source.count("<ScrollViewer") == 1
            assert 'MaxHeight="{TemplateBinding MaxDropDownHeight}"' in source
        else:
            assert "<ScrollViewer" not in source
        assert "<DataGrid" not in source


def test_wpf_busy_overlay_has_lightweight_accessible_reduced_motion_animation():
    wpf = ROOT / "launcher" / "Wpf"
    xaml = (wpf / "MainWindow.xaml").read_text(encoding="utf-8")
    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")

    for marker in (
        'x:Name="BusyOverlay"',
        'x:Name="BusySpinner"',
        'x:Name="BusyMessage"',
        'x:Name="BusyElapsed"',
        'AutomationProperties.LiveSetting="Polite"',
        'Duration="0:0:0.85"',
        'RepeatBehavior="Forever"',
        'BeginStoryboard x:Name="BusySpinnerStoryboard"',
        'StopStoryboard BeginStoryboardName="BusySpinnerStoryboard"',
    ):
        assert marker in xaml
    assert "SystemParameters.ClientAreaAnimation" in code
    assert "!App.IsLayoutSmokeTest" in code
    assert "await Dispatcher.Yield(DispatcherPriority.Render);" in code
    assert 'BusyElapsedText = $"経過 ' in code
    assert "Task.Delay" not in code.split("private async Task RunBusyAsync", 1)[1].split(
        "private static string? ExtractBackendError", 1
    )[0]


def test_wpf_fast_loading_keeps_full_validation_on_save_and_is_layout_audited():
    wpf = ROOT / "launcher" / "Wpf"
    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    client = (wpf / "PythonCliClient.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    build = (ROOT / "build_uid_editor.ps1").read_text(encoding="utf-8")

    load_pals = code.split("private async Task LoadPalsCoreAsync", 1)[1].split(
        "private void LoadPayload", 1
    )[0]
    assert '"--fast-read-only"' in load_pals
    assert "Task.Run" in load_pals
    assert '"import-pals", "--save"' in code
    assert '"--dry-run", "--json", "--skip-opening-backup"' in code
    assert 'new[] { "ui-catalog", "--compact" }' in code
    assert "Task.WhenAll(catalogTask, worldsTask)" in code
    assert "ConcurrentDictionary<string, string>" in client
    assert "ConfigureAwait(false)" in client
    for marker in (
        "SetLayoutSmokeBusyState",
        "InspectBusyOverlay",
        "busy_overlay_themes_validated",
        "busy_overlay_minimum_contrast",
        "busy-overlay-light-minimum-100.png",
        "busy-overlay-dark-minimum-100.png",
    ):
        assert marker in smoke or marker in build


def test_wpf_main_window_uses_tabs_paging_icons_and_required_pal_actions():
    source = (ROOT / "launcher" / "Wpf" / "MainWindow.xaml").read_text(
        encoding="utf-8"
    )

    for tab in ("基本", "成長・強化", "スキル", "作業・所有", "差分・ログ"):
        assert f'Header="{tab}"' in source
    for action in (
        "パルIDを選択…",
        "最強化（安全な全習得）",
        "パルを一括複製…",
        "差分確認して保存",
    ):
        assert action in source
    assert 'ItemsSource="{Binding VisiblePals}"' in source
    assert 'Source="{Binding IconPath, IsAsync=True}"' in source
    assert 'Click="PreviousPage_Click"' in source
    assert 'Click="NextPage_Click"' in source


def test_wpf_maximize_preflights_one_pal_before_ui_replace_and_preserves_optional_awakening():
    wpf = ROOT / "launcher" / "Wpf"
    model = (wpf / "Models.cs").read_text(encoding="utf-8")
    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")

    assert 'WriteOptionalBoolean("awakening", Awakening);' in model
    optional_boolean = model.split("private void WriteOptionalBoolean", 1)[1].split(
        "private void WriteArray", 1
    )[0]
    assert "hasMaterializedBoolean" in optional_boolean
    assert "if (value || hasMaterializedBoolean)" in optional_boolean
    for marker in (
        '("awakening-missing", false)',
        '("awakening-null", true)',
        "未変更のfalseで元JSON形状を保持できません",
        "trueへの変更時に覚醒フィールドを作成できません",
        "作成後の覚醒フィールドをfalseへ戻せません",
    ):
        assert marker in smoke

    maximize = code.split("private async void Maximize_Click", 1)[1].split(
        "private async void Duplicate_Click", 1
    )[0]
    for marker in (
        "ValidateSinglePalPayloadAsync",
        '"maximize-validation-input"',
        '"最強化の事前検証"',
    ):
        assert marker in maximize
    for marker in (
        "CreateSinglePalValidationPayload",
        '"import-pals", "--save"',
        '"--dry-run", "--json", "--skip-opening-backup"',
        "expectedPalCount: 1",
        "TryDelete(validationInput);",
    ):
        assert marker in code
    assert maximize.index("ValidateSinglePalPayloadAsync(") < maximize.index(
        "LoadPayload(maximized"
    )

    complete_check = code.split("private void EnsureCompleteImportResult", 1)[1].split(
        "private static Dictionary", 1
    )[0]
    assert "int? expectedPalCount = null" in complete_check
    assert "int expected = expectedPalCount ?? _allPals.Count;" in complete_check

    save_handler = code.split("private async void DryRunSave_Click", 1)[1].split(
        "private async Task<string> WriteCurrentPayloadAsync", 1
    )[0]
    assert 'EnsureCompleteImportResult(dryRun, "保存前の事前検証");' in save_handler
    assert 'EnsureCompleteImportResult(committed, "保存結果");' in save_handler


def test_wpf_pal_list_adapts_visible_rows_without_scrollbars():
    wpf = ROOT / "launcher" / "Wpf"
    xaml = (wpf / "MainWindow.xaml").read_text(encoding="utf-8")
    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")

    for marker in (
        'x:Name="PalList"',
        'x:Name="PalListPager"',
        'ScrollViewer.VerticalScrollBarVisibility="Disabled"',
        'ScrollViewer.HorizontalScrollBarVisibility="Disabled"',
        'MinHeight="48"',
        'Margin="0,0,0,4"',
    ):
        assert marker in xaml
    for marker in (
        "MinimumPageSize = 5",
        "MaximumPageSize = 8",
        "Window_SizeChanged",
        "QueuePalPageSizeUpdate",
        "UpdatePalPageSize",
        "firstVisibleIndex",
        "_filteredPals.Skip(_pageIndex * _pageSize).Take(_pageSize)",
    ):
        assert marker in code
    for marker in (
        "Enumerable.Range(0, 12)",
        "InspectPagedPalList",
        "パル一覧にスクロールバーが表示されています",
        "パル一覧の行が一覧領域またはページ送り操作と重なっています",
        "minimumVisiblePals: sizeName == \"default\" ? 8 : 5",
    ):
        assert marker in smoke


def test_wpf_pal_picker_is_icon_grid_with_search_and_page_navigation():
    source = (ROOT / "launcher" / "Wpf" / "PalPickerWindow.xaml").read_text(
        encoding="utf-8"
    )

    assert 'ItemsSource="{Binding VisibleItems}"' in source
    assert 'Source="{Binding IconPath, IsAsync=True}"' in source
    assert 'Click="Previous_Click"' in source
    assert 'Click="Next_Click"' in source
    assert 'TextChanged="Search_TextChanged"' in source


def test_wpf_skill_fields_use_character_scoped_multi_selection_dialog():
    wpf = ROOT / "launcher" / "Wpf"
    main = (wpf / "MainWindow.xaml").read_text(encoding="utf-8")
    picker = (wpf / "SkillPickerWindow.xaml").read_text(encoding="utf-8")
    picker_code = (wpf / "SkillPickerWindow.xaml.cs").read_text(encoding="utf-8")
    model = (wpf / "Models.cs").read_text(encoding="utf-8")

    # Skill IDs are never accepted from an editable free-form textbox.
    for binding in (
        "PassiveSkillsText, UpdateSourceTrigger",
        "ActiveSkillsText, UpdateSourceTrigger",
        "MasteredSkillsText, UpdateSourceTrigger",
    ):
        assert binding not in main
    for handler in (
        "OpenPassiveSkillPicker_Click",
        "OpenActiveSkillPicker_Click",
        "OpenMasteredSkillPicker_Click",
    ):
        assert f'Click="{handler}"' in main

    assert 'SelectionMode="Extended"' in picker
    assert 'ItemsSource="{Binding VisibleCandidates}"' in picker
    assert 'ItemsSource="{Binding CurrentItems}"' in picker
    assert "名前・ID・説明を検索" in picker
    assert "このパルで使用可能な候補" in picker
    assert "character_skill_sets" in model
    assert "TryGetCharacterSkillSet" in picker_code
    assert "DefaultPassiveSkillIds" in picker_code
    assert "_hasAuditedCandidates" in picker_code
    assert "IsProtectedExisting = !known" in picker_code
    assert "EPalWazaID::" in model
    for detail_label in ("付与元区分:", "ランク", "属性:", "威力", "CT ", "レベル{level}習得", "習得元:"):
        assert detail_label in picker_code


def test_wpf_character_picker_uses_only_audited_selectable_forms():
    model = (ROOT / "launcher" / "Wpf" / "Models.cs").read_text(encoding="utf-8")
    code = (ROOT / "launcher" / "Wpf" / "MainWindow.xaml.cs").read_text(
        encoding="utf-8"
    )

    assert 'JsonPropertyName("selectable_characters")' in model
    assert "_catalog.SelectableCharacters.Count == 0" in code
    assert "pickerItems = _catalog.SelectableCharacters.ToList()" in code
    assert "StringComparison.Ordinal)))" in code
    assert "Id = SelectedPal.CharacterId" in code
    assert "pickerItems.RemoveAll" in code
    assert "new(pickerItems, SelectedPal.CharacterId)" in code
    assert "new(_catalog.Characters, SelectedPal.CharacterId)" not in code


def test_wpf_uses_dynamic_windows_theme_palette_and_real_rounded_borders():
    app = (ROOT / "launcher" / "Wpf" / "App.xaml").read_text(encoding="utf-8")
    theme = (ROOT / "launcher" / "Wpf" / "ThemeManager.cs").read_text(
        encoding="utf-8"
    )

    assert "AppsUseLightTheme" in theme
    assert "SystemParameters.HighContrast" in theme
    assert "DwmSetWindowAttribute" in theme
    assert "DynamicResource AppBackgroundBrush" in app
    assert 'Property="CornerRadius" Value="12"' in app
    assert 'CornerRadius="8"' in app
    assert 'Property="Opacity"' not in app
    assert 'Property="UseLayoutRounding" Value="True"' in app
    assert 'Property="SnapsToDevicePixels" Value="True"' in app


def test_wpf_selected_tab_header_uses_a_complete_readable_theme_template():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    namespace_uri = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml_uri = "http://schemas.microsoft.com/winfx/2006/xaml"
    namespace = {"wpf": namespace_uri}
    app_root = ET.fromstring((wpf / "App.xaml").read_text(encoding="utf-8"))

    tab_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get("TargetType") == "TabItem"
        and f"{{{xaml_uri}}}Key" not in style.attrib
    )
    setters = {
        setter.attrib["Property"]: setter.attrib.get("Value")
        for setter in tab_style.findall("./wpf:Setter", namespace)
    }
    assert setters["Background"] == "{DynamicResource SurfaceAltBrush}"
    assert setters["Foreground"] == "{DynamicResource ForegroundBrush}"
    assert setters["BorderBrush"] == "{DynamicResource BorderBrush}"
    assert setters["FocusVisualStyle"] == "{x:Null}"

    template = tab_style.find(
        "./wpf:Setter[@Property='Template']/wpf:Setter.Value/wpf:ControlTemplate",
        namespace,
    )
    assert template is not None
    chrome = template.find(
        f".//wpf:Border[@{{{xaml_uri}}}Name='TabChrome']", namespace
    )
    header = template.find(
        f".//wpf:ContentPresenter[@{{{xaml_uri}}}Name='TabHeaderContent']",
        namespace,
    )
    assert chrome is not None
    assert chrome.attrib["Background"] == "{TemplateBinding Background}"
    assert chrome.attrib["BorderBrush"] == "{TemplateBinding BorderBrush}"
    assert chrome.attrib["BorderThickness"] == "{TemplateBinding BorderThickness}"
    assert header is not None
    assert header.attrib["ContentSource"] == "Header"
    assert header.attrib["TextElement.Foreground"] == (
        "{TemplateBinding Foreground}"
    )

    triggers = {
        (trigger.attrib["Property"], trigger.attrib["Value"]): trigger
        for trigger in template.findall(
            "./wpf:ControlTemplate.Triggers/wpf:Trigger", namespace
        )
    }
    assert set(triggers) == {
        ("IsMouseOver", "True"),
        ("IsSelected", "True"),
        ("IsKeyboardFocusWithin", "True"),
        ("IsEnabled", "False"),
    }
    selected_setters = {
        setter.attrib["Property"]: setter.attrib.get("Value")
        for setter in triggers[("IsSelected", "True")].findall(
            "./wpf:Setter", namespace
        )
    }
    assert selected_setters["Background"] == "{DynamicResource SelectionBrush}"
    assert selected_setters["Foreground"] == "{DynamicResource ForegroundBrush}"
    assert selected_setters["BorderBrush"] == "{DynamicResource AccentBrush}"
    assert selected_setters["Panel.ZIndex"] == "1"

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "SelectedTabAudit",
        "InspectSelectedTabHeader",
        'selected.Template.FindName("TabChrome", selected)',
        '"TabHeaderContent"',
        "ContrastRatio(renderedForeground, chrome.Background)",
        "audit.ValidatedHeaders.Add(headerText)",
        "selected_tab_expected = expectedSelectedTabHeaders.Count",
        "selected_tab_validated = selectedTabAudits.ToDictionary",
        "selected_tab_minimum_contrast = selectedTabAudits.ToDictionary",
    ):
        assert marker in smoke


def test_wpf_picker_client_frames_tooltips_and_skill_lists_are_fully_themed():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    namespace_uri = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml_uri = "http://schemas.microsoft.com/winfx/2006/xaml"
    namespace = {"wpf": namespace_uri}
    app_root = ET.fromstring((wpf / "App.xaml").read_text(encoding="utf-8"))

    window_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get(f"{{{xaml_uri}}}Key") == "AppWindowStyle"
    )
    assert window_style.attrib["TargetType"] == "Window"
    implicit_window_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get("TargetType") == "Window"
        and f"{{{xaml_uri}}}Key" not in style.attrib
    )
    assert implicit_window_style.attrib["BasedOn"] == (
        "{StaticResource AppWindowStyle}"
    )

    parsed_windows = {
        name: ET.fromstring((wpf / name).read_text(encoding="utf-8"))
        for name in (
            "MainWindow.xaml",
            "PalPickerWindow.xaml",
            "SkillPickerWindow.xaml",
            "DuplicateCountWindow.xaml",
        )
    }
    for root in parsed_windows.values():
        assert root.attrib["Style"] == "{StaticResource AppWindowStyle}"
    for name in ("PalPickerWindow.xaml", "SkillPickerWindow.xaml", "DuplicateCountWindow.xaml"):
        root = parsed_windows[name]
        client = root.find("./wpf:Border", namespace)
        assert client is not None
        assert client.attrib[f"{{{xaml_uri}}}Name"] == "ClientBackground"
        assert client.attrib["Tag"] in {
            "PickerClientChrome",
            "DuplicateCountClientChrome",
        }
        assert client.attrib["Background"] == "{DynamicResource AppBackgroundBrush}"
        assert client.attrib["Padding"] == "14"
        assert client.attrib.get("Margin", "0") in {"0", "0,0,0,0"}

    tooltip_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get("TargetType") == "ToolTip"
        and f"{{{xaml_uri}}}Key" not in style.attrib
    )
    tooltip_template = tooltip_style.find(
        "./wpf:Setter[@Property='Template']/wpf:Setter.Value/wpf:ControlTemplate",
        namespace,
    )
    assert tooltip_template is not None
    assert tooltip_template.find(
        f".//wpf:Border[@{{{xaml_uri}}}Name='ToolTipChrome']", namespace
    ) is not None
    tooltip_content = tooltip_template.find(
        f".//wpf:ContentPresenter[@{{{xaml_uri}}}Name='ToolTipContent']",
        namespace,
    )
    assert tooltip_content is not None
    assert tooltip_content.attrib["TextElement.Foreground"] == (
        "{TemplateBinding Foreground}"
    )

    skill_root = parsed_windows["SkillPickerWindow.xaml"]
    skill_lists = skill_root.findall(".//wpf:ListBox", namespace)
    assert len(skill_lists) == 2
    for skill_list in skill_lists:
        assert skill_list.attrib["HorizontalContentAlignment"] == "Stretch"
        assert skill_list.attrib["ScrollViewer.HorizontalScrollBarVisibility"] == (
            "Disabled"
        )

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "InspectPickerClientChrome",
        "InspectThemedToolTip",
        "PickerClientChrome",
        "ToolTipChrome",
        "EdgeColorMatchRatio",
        "pal-picker-{themeKey}-100.png",
        "pal-picker-tooltip-{themeKey}-100.png",
        "skill-picker-frame-{themeKey}-100.png",
        "pal_picker_themes_validated",
        "pal_picker_edge_minimum_match",
        "pal_picker_visible_scrollbars",
        "skill_picker_frame_themes_validated",
        "skill_picker_visible_horizontal_scrollbars",
        "tooltip_themes_validated",
        "tooltip_minimum_contrast",
    ):
        assert marker in smoke


def test_wpf_combo_dropdown_items_are_readable_in_dark_and_light_themes():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    namespace_uri = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml_uri = "http://schemas.microsoft.com/winfx/2006/xaml"
    namespace = {"wpf": namespace_uri}
    app_root = ET.fromstring((wpf / "App.xaml").read_text(encoding="utf-8"))
    window_root = ET.fromstring(
        (wpf / "MainWindow.xaml").read_text(encoding="utf-8")
    )

    item_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get(f"{{{xaml_uri}}}Key") == "ThemedComboBoxItemStyle"
    )
    assert item_style.attrib["TargetType"] == "ComboBoxItem"
    setters = {
        setter.attrib["Property"]: setter.attrib.get("Value")
        for setter in item_style.findall("./wpf:Setter", namespace)
    }
    assert setters["Background"] == "{DynamicResource InputBrush}"
    assert setters["Foreground"] == "{DynamicResource ForegroundBrush}"
    assert setters["HorizontalContentAlignment"] == "Stretch"
    assert int(setters["MinHeight"]) >= 30
    template_border = item_style.find(
        "./wpf:Setter[@Property='Template']/wpf:Setter.Value/"
        "wpf:ControlTemplate/wpf:Border",
        namespace,
    )
    assert template_border is not None
    assert template_border.attrib[f"{{{xaml_uri}}}Name"] == "ItemChrome"
    assert template_border.attrib["Background"] == "{TemplateBinding Background}"

    trigger_values = {
        (trigger.attrib["Property"], trigger.attrib["Value"]): {
            setter.attrib["Property"]: setter.attrib.get("Value")
            for setter in trigger.findall("./wpf:Setter", namespace)
        }
        for trigger in item_style.findall(
            "./wpf:Style.Triggers/wpf:Trigger", namespace
        )
    }
    for state in ("IsHighlighted", "IsSelected"):
        assert trigger_values[(state, "True")]["Background"] == (
            "{DynamicResource SelectionBrush}"
        )
        assert trigger_values[(state, "True")]["Foreground"] == (
            "{DynamicResource ForegroundBrush}"
        )

    combo_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get("TargetType") == "ComboBox"
        and f"{{{xaml_uri}}}Key" not in style.attrib
    )
    combo_setters = {
        setter.attrib["Property"]: setter.attrib.get("Value")
        for setter in combo_style.findall("./wpf:Setter", namespace)
    }
    assert combo_setters["ItemContainerStyle"] == (
        "{StaticResource ThemedComboBoxItemStyle}"
    )

    toggle_style = next(
        style
        for style in app_root.findall(".//wpf:Style", namespace)
        if style.attrib.get(f"{{{xaml_uri}}}Key") == "ThemedComboBoxToggleStyle"
    )
    assert toggle_style.attrib["TargetType"] == "ToggleButton"
    toggle_template = toggle_style.find(
        "./wpf:Setter[@Property='Template']/wpf:Setter.Value/wpf:ControlTemplate",
        namespace,
    )
    assert toggle_template is not None
    combo_chrome = toggle_template.find(
        f".//wpf:Border[@{{{xaml_uri}}}Name='ComboChrome']", namespace
    )
    selection_content = toggle_template.find(
        f".//wpf:ContentPresenter[@{{{xaml_uri}}}Name='SelectionContent']",
        namespace,
    )
    drop_down_arrow = toggle_template.find(
        f".//wpf:Path[@{{{xaml_uri}}}Name='DropDownArrow']", namespace
    )
    assert combo_chrome is not None
    assert combo_chrome.attrib["Background"] == "{TemplateBinding Background}"
    assert combo_chrome.attrib["BorderBrush"] == "{TemplateBinding BorderBrush}"
    assert selection_content is not None
    assert selection_content.attrib["Content"] == "{TemplateBinding Content}"
    assert selection_content.attrib["ContentTemplate"] == (
        "{TemplateBinding ContentTemplate}"
    )
    assert selection_content.attrib["ContentStringFormat"] == (
        "{TemplateBinding ContentStringFormat}"
    )
    assert selection_content.attrib["TextElement.Foreground"] == (
        "{TemplateBinding Foreground}"
    )
    assert drop_down_arrow is not None
    assert drop_down_arrow.attrib["Fill"] == "{TemplateBinding Foreground}"

    combo_template = combo_style.find(
        "./wpf:Setter[@Property='Template']/wpf:Setter.Value/wpf:ControlTemplate",
        namespace,
    )
    assert combo_template is not None
    drop_down_toggle = combo_template.find(
        f".//wpf:ToggleButton[@{{{xaml_uri}}}Name='DropDownToggle']", namespace
    )
    assert drop_down_toggle is not None
    assert drop_down_toggle.attrib["Style"] == (
        "{StaticResource ThemedComboBoxToggleStyle}"
    )
    assert drop_down_toggle.attrib["Content"] == (
        "{TemplateBinding SelectionBoxItem}"
    )
    assert drop_down_toggle.attrib["ContentTemplate"] == (
        "{TemplateBinding SelectionBoxItemTemplate}"
    )
    assert drop_down_toggle.attrib["ContentStringFormat"] == (
        "{TemplateBinding SelectionBoxItemStringFormat}"
    )
    assert drop_down_toggle.attrib["IsChecked"] == (
        "{Binding IsDropDownOpen, Mode=TwoWay, "
        "RelativeSource={RelativeSource TemplatedParent}}"
    )
    popup = combo_template.find(
        f".//wpf:Popup[@{{{xaml_uri}}}Name='PART_Popup']", namespace
    )
    popup_chrome = combo_template.find(
        f".//wpf:Border[@{{{xaml_uri}}}Name='PopupChrome']", namespace
    )
    assert popup is not None
    assert popup.attrib["IsOpen"] == "{TemplateBinding IsDropDownOpen}"
    assert popup_chrome is not None
    assert popup_chrome.attrib["Background"] == "{DynamicResource InputBrush}"
    assert popup_chrome.attrib["BorderBrush"] == "{DynamicResource BorderBrush}"

    combo_tags = {
        combo.attrib.get("Tag")
        for combo in window_root.findall(".//wpf:ComboBox", namespace)
    }
    assert combo_tags == {
        "WorldSelector",
        "UserSelector",
        "LocationSelector",
        "GenderSelector",
        "WorkSuitabilityRank",
    }

    user_combo = next(
        combo
        for combo in window_root.findall(".//wpf:ComboBox", namespace)
        if combo.attrib.get("Tag") == "UserSelector"
    )
    label = user_combo.find(
        "./wpf:ComboBox.ItemTemplate/wpf:DataTemplate/wpf:TextBlock", namespace
    )
    assert label is not None
    assert label.attrib["Text"] == "{Binding DisplayLabel}"
    assert label.attrib["ToolTip"] == "{Binding DisplayLabel}"
    assert label.attrib["TextTrimming"] == "CharacterEllipsis"
    assert label.attrib["TextWrapping"] == "NoWrap"

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    assert "InspectUserSelectorAsync" in smoke
    assert "selector.IsDropDownOpen = true" in smoke
    assert "combo-users-{themeKey}-100.png" in smoke
    assert 'item.Template.FindName("ItemChrome", item)' in smoke
    assert "ContrastRatio(label.Foreground, chrome.Background)" in smoke
    assert "contrast < 4.5" in smoke
    assert "label.Text.Contains('\\uFFFD')" in smoke
    for marker in (
        "InspectClosedComboBoxes",
        '"WorldSelector"',
        '"UserSelector"',
        '"LocationSelector"',
        '"GenderSelector"',
        'tag == "WorkSuitabilityRank"',
        '$"WorkSuitabilityRank:{workItem.Id}"',
        'toggle.Template.FindName("ComboChrome", toggle)',
        '"SelectionContent"',
        '"DropDownArrow"',
        '"PART_Popup"',
        '"PopupChrome"',
        "TextElement.GetForeground(presenter)",
        "ContrastRatio(renderedForeground, chrome.Background)",
        "audit.MinimumContrast = Math.Min",
        "audit.ValidatedIds.Add(id)",
        "expectedClosedComboIds.UnionWith(WorkSuitabilityCatalog.All.Select",
        "audit.ValidatedIds.SetEquals(expectedClosedComboIds)",
        "closed_combo_expected = expectedClosedComboIds.Count",
        "closed_combo_validated = closedComboAudits.ToDictionary",
        "closed_combo_minimum_contrast = closedComboAudits.ToDictionary",
        "VisualBrush brush = new(root)",
        "opaqueCoverage < minimumOpaqueCoverage",
    ):
        assert marker in smoke
    assert "!IsOpaqueSolid(chrome.Background)" in smoke
    assert "!IsOpaqueSolid(renderedForeground)" in smoke
    assert "!IsOpaqueSolid(popupChrome.Background)" in smoke


def test_wpf_unknown_or_unsupported_fields_are_rendered_read_only():
    model = (ROOT / "launcher" / "Wpf" / "Models.cs").read_text(encoding="utf-8")
    window = (ROOT / "launcher" / "Wpf" / "MainWindow.xaml").read_text(
        encoding="utf-8"
    )

    for property_name in (
        "CanEditLevel",
        "CanEditHp",
    ):
        assert property_name in model
        assert f"{{Binding {property_name}, Converter={{StaticResource InverseBool}}}}" in window
    for property_name in (
        "CanEditPassiveSkills",
        "CanEditActiveSkills",
        "CanEditMasteredSkills",
    ):
        assert property_name in model
        assert f'IsEnabled="{{Binding {property_name}}}"' in window
    assert "CanEditWorkSuitability" in model
    assert 'ItemsSource="{Binding WorkSuitabilities}"' in window
    assert 'IsEnabled="{Binding IsEditable}"' in window
    assert 'ItemsSource="{Binding GenderOptions}"' in window
    assert 'SelectedItem="{Binding GenderDisplay' in window
    code = (ROOT / "launcher" / "Wpf" / "MainWindow.xaml.cs").read_text(
        encoding="utf-8"
    )
    assert 'commitArguments.Add("--new-instance-id")' in code
    assert "planned[index].InstanceId" in code
    assert "planned[index].SlotIndex != actualSlot" in code


def test_wpf_all_editable_numeric_fields_have_exact_input_bounds():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    local = "clr-namespace:PalworldUIDPalEditor.Wpf"
    root = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    controls = {}
    for textbox in root.findall(f".//{{{presentation}}}TextBox"):
        if textbox.attrib.get(f"{{{local}}}BoundedNumericInput.IsEnabled") != "True":
            continue
        binding = textbox.attrib.get("Text", "")
        field = binding.removeprefix("{Binding ").split(",", 1)[0]
        controls[field] = textbox.attrib

    expected = {
        "Level": ("1", "{Binding LevelMaximum, ElementName=RootWindow}", None),
        "Exp": ("0", "{Binding ExpMaximum, ElementName=RootWindow}", None),
        "Hp": ("0", "{Binding HpMaximum, ElementName=RootWindow}", "3"),
        "HpIv": ("0", "{Binding IvMaximum, ElementName=RootWindow}", None),
        "AttackIv": ("0", "{Binding IvMaximum, ElementName=RootWindow}", None),
        "DefenseIv": ("0", "{Binding IvMaximum, ElementName=RootWindow}", None),
        "MeleeIv": ("0", "{Binding IvMaximum, ElementName=RootWindow}", None),
        "CondensationRank": (
            "1",
            "{Binding CondensationMaximum, ElementName=RootWindow}",
            None,
        ),
        "FriendshipPoints": (
            "0",
            "{Binding FriendshipMaximum, ElementName=RootWindow}",
            None,
        ),
        "SoulHp": ("0", "{Binding SoulMaximum, ElementName=RootWindow}", None),
        "SoulAttack": ("0", "{Binding SoulMaximum, ElementName=RootWindow}", None),
        "SoulDefense": ("0", "{Binding SoulMaximum, ElementName=RootWindow}", None),
        "SoulWorkSpeed": ("0", "{Binding SoulMaximum, ElementName=RootWindow}", None),
        "FavoriteIndex": ("0", "{Binding FavoriteMaximum, ElementName=RootWindow}", None),
    }
    assert set(controls) == set(expected)
    for field, (minimum, maximum, decimals) in expected.items():
        assert controls[field][f"{{{local}}}BoundedNumericInput.Minimum"] == minimum
        assert controls[field][f"{{{local}}}BoundedNumericInput.Maximum"] == maximum
        assert controls[field].get(
            f"{{{local}}}BoundedNumericInput.DecimalPlaces"
        ) == decimals

    behavior = (wpf / "BoundedNumericInput.cs").read_text(encoding="utf-8")
    model = (wpf / "Models.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "PreviewTextInput",
        "PreviewKeyDown",
        "CommandManager.AddPreviewExecutedHandler",
        "CommandManager.RemovePreviewExecutedHandler",
        "ApplicationCommands.Cut",
        "DataObject.AddPastingHandler",
        "args.CancelCommand()",
        "SetCurrentValue(TextBox.TextProperty",
        "BigInteger.TryParse",
        "NumberStyles.AllowDecimalPoint",
        "candidate.Length - decimalPoint - 1 > decimalPlaces",
        "textBox.IsReadOnly",
    ):
        assert marker in behavior
    assert 'throw new FormatException($"{field}は空欄にできません")' in model
    assert "bounded-numeric-empty: 既存整数欄の空欄" in smoke
    assert "bounded-numeric-empty: 既存小数欄の空欄" in smoke


def test_wpf_bulk_duplicate_dialog_is_themed_bounded_and_atomic_contract():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml = "http://schemas.microsoft.com/winfx/2006/xaml"
    local = "clr-namespace:PalworldUIDPalEditor.Wpf"
    root = ET.fromstring(
        (wpf / "DuplicateCountWindow.xaml").read_text(encoding="utf-8")
    )
    assert root.attrib["Style"] == "{StaticResource AppWindowStyle}"
    assert root.attrib["WindowStartupLocation"] == "CenterOwner"
    assert root.attrib["ShowInTaskbar"] == "False"
    client = root.find(f"./{{{presentation}}}Border")
    assert client is not None
    assert client.attrib[f"{{{xaml}}}Name"] == "ClientBackground"
    assert client.attrib["Background"] == "{DynamicResource AppBackgroundBrush}"
    count = next(
        item
        for item in root.findall(f".//{{{presentation}}}TextBox")
        if item.attrib.get(f"{{{xaml}}}Name") == "CountTextBox"
    )
    assert count.attrib[f"{{{local}}}BoundedNumericInput.IsEnabled"] == "True"
    assert count.attrib[f"{{{local}}}BoundedNumericInput.Minimum"] == "1"
    assert count.attrib[f"{{{local}}}BoundedNumericInput.Maximum"] == (
        "{Binding MaximumCount}"
    )

    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    for marker in (
        '"--count", requestedCount.ToString',
        '_exportPayload?["duplication_capacity"]',
        'capacity?["effective_maximum"]',
        'dryRun["duplicates"] is not JsonArray',
        'commitArguments.Add("--new-instance-id")',
        '"--expected-plan-sha256", planSha',
        'committed["duplicates"] is not JsonArray',
        'committed["duplicate_plan_sha256"]',
        'dryRun["source_snapshot_sha256"]',
        'dryRun["source_snapshot"] is not JsonObject',
        "diskPassives.SequenceEqual(sourcePassiveIds",
        "CaptureEditorState()",
        "_diskEditorState",
        "複製は保存済みです",
        "二重複製を避けるため",
        "JsonNode.DeepEquals(_exportPayload, _diskPayloadSnapshot)",
        "先に「差分確認して保存」",
    ):
        assert marker in code
    duplicate_guard = code.split("private bool CanDuplicateWithoutLosingEdits()", 1)[1].split(
        "private string CaptureEditorState()", 1
    )[0]
    assert duplicate_guard.index("ApplyModelsToPayload()") < duplicate_guard.index(
        "JsonNode.DeepEquals(_exportPayload, _diskPayloadSnapshot)"
    )
    assert "表示状態の差異はありましたが、保存対象JSONは未変更です" in duplicate_guard
    assert code.count("MarkCurrentPayloadAsDiskBaseline();") == 1
    save_handler = code.split("private async void DryRunSave_Click", 1)[1].split(
        "private async Task<string> WriteCurrentPayloadAsync", 1
    )[0]
    assert "EnsureCompleteImportResult(dryRun" in save_handler
    assert "EnsureDryRunCoversIntendedChanges" in save_handler
    assert "JsonNode.DeepEquals(reviewedChanges, committedChanges)" in save_handler
    assert save_handler.index("await LoadPalsCoreAsync(preferredInstanceId)") < save_handler.index(
        "保存と再読込確認が完了しました"
    )
    model_code = (wpf / "Models.cs").read_text(encoding="utf-8")
    write_array = model_code.split("private void WriteArray", 1)[1].split(
        "private void WriteObject", 1
    )[0]
    assert ".Distinct(" not in write_array
    load_payload = code.split("private void LoadPayload", 1)[1].split(
        "private void Filter_TextChanged", 1
    )[0]
    assert "PalSearchText = string.Empty" in load_payload
    assert 'LocationFilterComboBox.SelectedIndex = 0' in load_payload
    assert "selectedIndex / _pageSize" in load_payload


def test_wpf_bulk_delete_is_unselected_bounded_paged_and_sha_guarded():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml = "http://schemas.microsoft.com/winfx/2006/xaml"
    root = ET.fromstring((wpf / "BulkDeleteWindow.xaml").read_text(encoding="utf-8"))
    assert root.attrib["Style"] == "{StaticResource AppWindowStyle}"
    assert root.attrib["WindowStartupLocation"] == "CenterOwner"
    assert root.attrib["ShowInTaskbar"] == "False"
    client = root.find(f"./{{{presentation}}}Border")
    assert client is not None
    assert client.attrib[f"{{{xaml}}}Name"] == "ClientBackground"
    assert client.attrib["Tag"] == "BulkDeleteClientChrome"
    items = next(
        item
        for item in root.findall(f".//{{{presentation}}}ItemsControl")
        if item.attrib.get(f"{{{xaml}}}Name") == "DeletePalList"
    )
    assert items.attrib["ScrollViewer.VerticalScrollBarVisibility"] == "Disabled"
    assert items.attrib["ScrollViewer.HorizontalScrollBarVisibility"] == "Disabled"
    named_buttons = {
        item.attrib.get(f"{{{xaml}}}Name"): item
        for item in root.findall(f".//{{{presentation}}}Button")
        if item.attrib.get(f"{{{xaml}}}Name")
    }
    assert named_buttons["CancelButton"].attrib["IsDefault"] == "True"
    assert named_buttons["CancelButton"].attrib["IsCancel"] == "True"
    assert "IsDefault" not in named_buttons["ConfirmButton"].attrib

    dialog_code = (wpf / "BulkDeleteWindow.xaml.cs").read_text(encoding="utf-8")
    for marker in (
        'private string _selectedLocation = "パルボックス"',
        "private const int PageSize = 8",
        "_allItems.Count(item => item.IsChecked)",
        "selected.Length == 0",
        "selected.Length > _maximumSelection",
        "SystemParameters.WorkArea",
    ):
        assert marker in dialog_code

    main_xaml = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    delete_button = next(
        item
        for item in main_xaml.findall(f".//{{{presentation}}}Button")
        if item.attrib.get("Content") == "パルを一括削除…"
    )
    assert delete_button.attrib["Click"] == "BulkDelete_Click"
    assert delete_button.attrib["Style"] == "{StaticResource DangerButtonStyle}"

    main_code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    delete_handler = main_code.split("private async void BulkDelete_Click", 1)[1].split(
        "private static string Tail", 1
    )[0]
    for marker in (
        '"delete-pals"',
        'commitArguments.Add("--instance-id")',
        '"--expected-source-sha256", sourceSha',
        '"--expected-player-sha256", playerSha',
        '"--expected-plan-sha256", planSha',
        'dryRun["delete_plan_sha256"]',
        'committed["delete_plan_sha256"]',
        "MessageBoxResult.No",
        "完全バックアップ",
        "stillPresent.Length > 0",
        "削除は保存済みです",
    ):
        assert marker in delete_handler

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "InspectBulkDeleteDialog",
        "bulk-delete-{themeKey}-100.png",
        "bulkDeleteVisibleScrollbars",
        "一括削除選択画面が作業領域内に収まりません",
    ):
        assert marker in smoke


def test_wpf_alpha_conversion_uses_only_catalog_paired_forms():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    root = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    alpha_button = next(
        item
        for item in root.findall(f".//{{{presentation}}}Button")
        if item.attrib.get("Tag") == "AlphaPalConvert"
    )
    assert alpha_button.attrib["Content"] == "アルファパル化"
    assert alpha_button.attrib["Click"] == "ConvertToAlphaPal_Click"
    assert alpha_button.attrib["IsEnabled"] == (
        "{Binding CanConvertSelectedPalToAlpha, ElementName=RootWindow}"
    )
    assert alpha_button.attrib["ToolTipService.ShowOnDisabled"] == "True"
    assert "捕獲可能な通常パル" in alpha_button.attrib["ToolTip"]

    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    resolver = code.split("internal static bool TryResolveAlphaVariant(", 1)[1].split(
        "private void OpenPassiveSkillPicker_Click", 1
    )[0]
    for marker in (
        "AlphaCharacterPrefix",
        "catalog.SelectableCharacters.FirstOrDefault",
        "catalog.Characters.FirstOrDefault",
        "currentUsesBossPrefix",
        "must never become generic conversion targets",
        "currentId, candidate.Id, StringComparison.OrdinalIgnoreCase",
    ):
        assert marker in resolver
    assert "SelectedPal.ChangeCharacter(alphaCharacter);" in code
    assert "SelectedPal.IsRarePal = false;" in code
    assert "CanConvertSelectedPalToAlpha" in code

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        'Id = "Boss_SheepBall"',
        '"BOSS_KingWhale_otomo"',
        "alpha-conversion: 特殊BOSSを通常パルとして変換候補にしました",
        "InspectAlphaConversionButton",
    ):
        assert marker in smoke


def test_wpf_base_optimization_sets_the_requested_passive_skill_order():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    root = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    button = next(
        item
        for item in root.findall(f".//{{{presentation}}}Button")
        if item.attrib.get("Tag") == "BaseOptimization"
    )
    assert button.attrib["Content"] == "拠点用最適化"
    assert button.attrib["Click"] == "ApplyBaseOptimization_Click"
    assert button.attrib["IsEnabled"] == "{Binding CanEditPassiveSkills}"
    assert button.attrib["ToolTipService.ShowOnDisabled"] == "True"
    for label in ("超絶技巧", "希少", "職人気質", "まじめ"):
        assert label in button.attrib["ToolTip"]

    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    expected_ids = (
        "CraftSpeed_up3",
        "Rare",
        "CraftSpeed_up2",
        "CraftSpeed_up1",
    )
    positions = [code.index(f'"{passive_id}"') for passive_id in expected_ids]
    assert positions == sorted(positions)
    for marker in (
        "BaseOptimizationPassiveIds",
        "TryResolveBaseOptimizationPassives",
        "FindProtectedPassiveSkillIds",
        "item.Selectable is true",
        "保護対象のパッシブを置き換えます",
        '"optimize-passives-json", "--profile", profile',
        "ValidateSinglePalPayloadAsync",
        "LoadPayload(optimized, instanceId, markAsDiskBaseline: false);",
        "差分確認して保存してください",
    ):
        assert marker in code

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "base-optimization: パッシブ4種を指定順でJSONへ保存できません",
        "base-optimization: 未知または保護対象の既存パッシブを検出できません",
        "InspectBaseOptimizationButton",
        'Id = "CraftSpeed_up3"',
        'Id = "Rare"',
    ):
        assert marker in smoke


def test_wpf_farm_optimization_sets_the_requested_passive_skill_order():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    root = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    button = next(
        item
        for item in root.findall(f".//{{{presentation}}}Button")
        if item.attrib.get("Tag") == "FarmOptimization"
    )
    assert button.attrib["Content"] == "牧場最適化"
    assert button.attrib["Click"] == "ApplyFarmOptimization_Click"
    assert button.attrib["IsEnabled"] == "{Binding CanEditPassiveSkills}"
    assert button.attrib["ToolTipService.ShowOnDisabled"] == "True"
    for label in ("ワーカーホリック", "ダイエットマスター", "ポジティブ思考", "小食"):
        assert label in button.attrib["ToolTip"]

    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    expected_ids = (
        "PAL_Sanity_Down_2",
        "PAL_FullStomach_Down_2",
        "PAL_Sanity_Down_1",
        "PAL_FullStomach_Down_1",
    )
    positions = [code.index(f'"{passive_id}"') for passive_id in expected_ids]
    assert positions == sorted(positions)
    for marker in (
        "FarmOptimizationPassiveIds",
        "ApplyFarmOptimization_Click",
        "TryResolveFarmOptimizationPassives",
        "TryResolveOptimizationPassives",
        "FindProtectedPassiveSkillIds",
        "item.Selectable is true",
        "牧場最適化",
        "差分確認して保存してください",
    ):
        assert marker in code

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "farm-optimization: パッシブ4種を指定順でJSONへ保存できません",
        "farm-optimization: 監査済みの牧場用パッシブ4種を解決できません",
        "farm-optimization: ページ外のパルのパッシブをJSONへ保存できません",
        "InspectFarmOptimizationButton",
        'Id = "PAL_Sanity_Down_2"',
        'Id = "PAL_FullStomach_Down_1"',
    ):
        assert marker in smoke


def test_wpf_movement_and_attribute_combat_optimizations_are_safe_one_click_actions():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml = "http://schemas.microsoft.com/winfx/2006/xaml"
    root = ET.fromstring((wpf / "MainWindow.xaml").read_text(encoding="utf-8"))
    buttons = {
        item.attrib.get("Tag"): item
        for item in root.findall(f".//{{{presentation}}}Button")
        if item.attrib.get("Tag")
    }
    movement = buttons["MovementOptimization"]
    combat = buttons["CombatOptimization"]
    assert movement.attrib["Content"] == "移動最適化"
    assert movement.attrib["Click"] == "ApplyMovementOptimization_Click"
    assert combat.attrib["Content"] == "戦闘最適化"
    assert combat.attrib["Click"] == "ApplyCombatOptimization_Click"
    for button in (movement, combat):
        assert button.attrib["IsEnabled"] == "{Binding CanEditPassiveSkills}"
        assert button.attrib["ToolTipService.ShowOnDisabled"] == "True"
        assert "全置換" in button.attrib["ToolTip"]
        assert "まだ保存しません" in button.attrib["ToolTip"]
    for label in ("伝説", "神速", "走るのが得意", "すばしこい", "移動+80%"):
        assert label in movement.attrib["ToolTip"]
    for label in ("鬼神", "脳筋", "冷静沈着", "属性強化", "攻撃+70%"):
        assert label in combat.attrib["ToolTip"]

    grid = next(
        item
        for item in root.findall(f".//{{{presentation}}}UniformGrid")
        if item.attrib.get(f"{{{xaml}}}Name") == "OptimizationButtonGrid"
    )
    assert grid.attrib["Columns"] == "2"
    assert grid.attrib["Rows"] == "2"
    assert [item.attrib.get("Tag") for item in list(grid)] == [
        "BaseOptimization",
        "FarmOptimization",
        "MovementOptimization",
        "CombatOptimization",
    ]

    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    for passive_id in (
        "Legend",
        "MoveSpeed_up_3",
        "MoveSpeed_up_2",
        "MoveSpeed_up_1",
    ):
        assert passive_id in code
    for passive_id in (
        "PAL_ALLAttack_up3",
        "Noukin",
        "CoolTimeReduction_Up_1",
    ):
        assert passive_id in code
    for marker in (
        "ApplyPassiveOptimizationAsync",
        '"optimize-passives-json", "--profile", profile',
        "ValidateOptimizedPassiveResult",
        "ValidateSinglePalPayloadAsync",
        '"--dry-run", "--json", "--skip-opening-backup"',
        "LoadPayload(optimized, instanceId, markAsDiskBaseline: false);",
        'summary["hp_adjusted"]',
        'ReadStringArray(summary, "detected_elements")',
        'summary["effect_totals"]',
    ):
        assert marker in code

    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "InspectMovementOptimizationButton",
        "InspectCombatOptimizationButton",
        "InspectOptimizationButtonGrid",
        "movement-optimization: requested four-passive preset could not be resolved",
        "combat-optimization: sustained-attack core could not be resolved",
        'Id = "Noukin"',
        'Id = "MoveSpeed_up_2"',
    ):
        assert marker in smoke
    assert 'Id = "Musclehead"' not in smoke
    assert 'Id = "Runner"' not in smoke


def test_wpf_save_confirmation_keeps_actions_visible_for_long_diffs():
    import xml.etree.ElementTree as ET

    wpf = ROOT / "launcher" / "Wpf"
    presentation = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xaml = "http://schemas.microsoft.com/winfx/2006/xaml"
    root = ET.fromstring(
        (wpf / "SaveConfirmationWindow.xaml").read_text(encoding="utf-8")
    )
    assert root.attrib["Style"] == "{StaticResource AppWindowStyle}"
    assert root.attrib["WindowStartupLocation"] == "CenterOwner"
    assert root.attrib["ShowInTaskbar"] == "False"
    assert root.attrib["ResizeMode"] == "CanResize"
    assert "SizeToContent" not in root.attrib
    client = root.find(f"./{{{presentation}}}Border")
    assert client is not None
    assert client.attrib[f"{{{xaml}}}Name"] == "ClientBackground"
    assert client.attrib["Tag"] == "SaveConfirmationClientChrome"
    named = {
        element.attrib[f"{{{xaml}}}Name"]: element
        for element in root.iter()
        if f"{{{xaml}}}Name" in element.attrib
    }
    scroll = named["DiffScrollViewer"]
    assert scroll.tag == f"{{{presentation}}}ScrollViewer"
    assert scroll.attrib["VerticalScrollBarVisibility"] == "Auto"
    assert scroll.attrib["HorizontalScrollBarVisibility"] == "Auto"
    assert named["CancelButton"].attrib["IsCancel"] == "True"
    assert named["CancelButton"].attrib["IsDefault"] == "True"
    assert "IsDefault" not in named["ConfirmButton"].attrib

    dialog_code = (wpf / "SaveConfirmationWindow.xaml.cs").read_text(
        encoding="utf-8"
    )
    main_code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")
    for marker in (
        "ConstrainToWorkArea()",
        "SystemParameters.WorkArea",
        "Keyboard.Modifiers == ModifierKeys.Alt && key == Key.S",
        "CancelButton.Focus()",
    ):
        assert marker in dialog_code
    assert "SaveConfirmationWindow confirmation" in main_code
    assert "MessageBoxButton.YesNo" not in main_code.split(
        "private async void DryRunSave_Click", 1
    )[1].split("private async Task<string> WriteCurrentPayloadAsync", 1)[0]
    for marker in (
        "InspectSaveConfirmationDialog",
        "save-confirmation-{themeKey}-100.png",
        "save_confirmation_dialog_themes_validated",
        "ScrollableHeight <= 0",
        "保存確認画面が作業領域内に収まりません",
    ):
        assert marker in smoke


def test_wpf_work_suitability_uses_all_thirteen_bounded_japanese_controls():
    wpf = ROOT / "launcher" / "Wpf"
    model = (wpf / "Models.cs").read_text(encoding="utf-8")
    window = (wpf / "MainWindow.xaml").read_text(encoding="utf-8")
    code = (wpf / "MainWindow.xaml.cs").read_text(encoding="utf-8")
    smoke = (wpf / "LayoutSmokeRunner.cs").read_text(encoding="utf-8")

    expected = {
        "EmitFlame": "火おこし",
        "Watering": "水やり",
        "Seeding": "種まき",
        "GenerateElectricity": "発電",
        "Handcraft": "手作業",
        "Collection": "採集",
        "Deforest": "伐採",
        "Mining": "採掘",
        "ProductMedicine": "製薬",
        "Cool": "冷却",
        "Transport": "運搬",
        "MonsterFarm": "牧場",
        "OilExtraction": "原油抽出",
    }
    for asset_id, label in expected.items():
        assert f'("{asset_id}", "{label}")' in model

    assert "MinimumRank = 0" in model
    assert "MaximumRank = 10" in model
    assert '"work_suitability"' in model.split("CreatableFields", 1)[1]
    assert "WorkSuitabilities.Any(item => item.IsDirty)" in model
    assert 'ItemsSource="{Binding WorkSuitabilities}"' in window
    assert 'ItemsSource="{Binding RankOptions}"' in window
    assert 'SelectedItem="{Binding Rank, Mode=TwoWay' in window
    assert 'Tag="WorkSuitabilityJapaneseName"' in window
    assert 'Tag="WorkSuitabilityRank"' in window
    assert "WorkSuitabilityText, UpdateSourceTrigger" not in window
    assert 'UniformGrid Columns="2" Rows="7"' in window
    assert "maximized_work_suitability" in code
    assert "work_suitability_count" in code
    assert "AllWorkSuitabilitiesMaxed" in code
    assert "SelectedTabIndex = 3" in code
    assert "全13種=10をJSONへ保存できません" in smoke
    assert "未変更の元JSON構造を保持できません" in smoke
    assert "初回編集時だけ全13種をstageできません" in smoke
    assert "InspectWorkSuitability" in smoke
    assert "FormattedText" in smoke
    assert "作業適性の日本語ラベル数が不正です" in smoke
    assert "作業適性要素が完全に潰れています" in smoke


def test_wpf_readonly_textboxes_never_bind_back_into_readonly_properties():
    import xml.etree.ElementTree as ET

    path = ROOT / "launcher" / "Wpf" / "MainWindow.xaml"
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    namespace = {"wpf": "http://schemas.microsoft.com/winfx/2006/xaml/presentation"}
    bindings = []
    for textbox in root.findall(".//wpf:TextBox", namespace):
        if textbox.attrib.get("IsReadOnly") == "True":
            binding = textbox.attrib.get("Text", "")
            bindings.append(binding)
            assert "Mode=OneWay" in binding, binding

    assert len(bindings) >= 10


def test_wpf_project_and_build_script_publish_self_contained_x64_gui():
    project = (
        ROOT / "launcher" / "Wpf" / "PalworldUIDPalEditor.Wpf.csproj"
    ).read_text(encoding="utf-8")
    build = (ROOT / "build_uid_editor.ps1").read_text(encoding="utf-8")

    assert "<UseWPF>true</UseWPF>" in project
    assert "<TargetFramework>net8.0-windows</TargetFramework>" in project
    assert "--self-contained true" in build
    assert "--runtime win-x64" in build
    assert "-p:PublishSingleFile=true" in build
    assert "PalworldUIDPalEditorGUI.exe" in build
    assert '[ValidatePattern(\'^[A-Za-z0-9._-]+$\')]' in build
    assert '[string]$DistDirectoryName = "dist_uid_editor"' in build
    assert '$DistPath = Join-Path $Root $DistDirectoryName' in build
    assert "Invoke-WpfLayoutSmokeTest" in build
    assert "--layout-smoke-test" in build
    assert "layout-smoke.json" in build
    assert "Test-StrictChildPath" in build
    assert "WaitForExit(180000)" in build
    for report_property in (
        '"closed_combo_expected"',
        '"closed_combo_validated"',
        '"closed_combo_minimum_contrast"',
        '"selected_tab_expected"',
        '"selected_tab_validated"',
        '"selected_tab_minimum_contrast"',
        '"bounded_numeric_expected"',
        '"bounded_numeric_validated"',
        '"bounded_numeric_minimum_contrast"',
        '"bounded_numeric_guard_failures"',
        '"pal_picker_themes_validated"',
        '"pal_picker_edge_minimum_match"',
        '"pal_picker_visible_scrollbars"',
        '"skill_picker_frame_themes_validated"',
        '"skill_picker_visible_horizontal_scrollbars"',
        '"tooltip_themes_validated"',
        '"tooltip_minimum_contrast"',
        '"duplicate_count_dialog_themes_validated"',
        '"duplicate_count_dialog_edge_minimum_match"',
        '"bulk_delete_dialog_themes_validated"',
        '"bulk_delete_dialog_edge_minimum_match"',
        '"bulk_delete_visible_scrollbars"',
        '"save_confirmation_dialog_themes_validated"',
        '"save_confirmation_dialog_edge_minimum_match"',
    ):
        assert report_property in build
    assert "[int]$Report.closed_combo_expected -ne 17" in build
    assert "[int]$Report.closed_combo_validated.light -ne 17" in build
    assert "[int]$Report.closed_combo_validated.dark -ne 17" in build
    assert "[double]$Report.closed_combo_minimum_contrast.light -lt 4.5" in build
    assert "[double]$Report.closed_combo_minimum_contrast.dark -lt 4.5" in build
    assert "[int]$Report.selected_tab_expected -ne 5" in build
    assert "[int]$Report.selected_tab_validated.light -ne 5" in build
    assert "[int]$Report.selected_tab_validated.dark -ne 5" in build
    assert "[double]$Report.selected_tab_minimum_contrast.light -lt 4.5" in build
    assert "[double]$Report.selected_tab_minimum_contrast.dark -lt 4.5" in build
    assert "[int]$Report.bounded_numeric_expected -ne 15" in build
    assert "[int]$Report.bounded_numeric_validated.light -ne 15" in build
    assert "[int]$Report.bounded_numeric_validated.dark -ne 15" in build
    assert "[double]$Report.bounded_numeric_minimum_contrast.light -lt 4.5" in build
    assert "[double]$Report.bounded_numeric_minimum_contrast.dark -lt 4.5" in build
    assert "[int]$Report.bounded_numeric_guard_failures -ne 0" in build
    assert "[int]$Report.pal_picker_themes_validated -ne 2" in build
    assert "[double]$Report.pal_picker_edge_minimum_match -lt 0.995" in build
    assert "[int]$Report.pal_picker_visible_scrollbars -ne 0" in build
    assert "[int]$Report.skill_picker_frame_themes_validated -ne 2" in build
    assert "[int]$Report.skill_picker_visible_horizontal_scrollbars -ne 0" in build
    assert "[int]$Report.tooltip_themes_validated -ne 2" in build
    assert "[double]$Report.tooltip_minimum_contrast -lt 4.5" in build
    assert "[int]$Report.duplicate_count_dialog_themes_validated -ne 2" in build
    assert "[double]$Report.duplicate_count_dialog_edge_minimum_match -lt 0.995" in build
    assert "[int]$Report.bulk_delete_dialog_themes_validated -ne 2" in build
    assert "[double]$Report.bulk_delete_dialog_edge_minimum_match -lt 0.995" in build
    assert "[int]$Report.bulk_delete_visible_scrollbars -ne 0" in build
    assert "[int]$Report.save_confirmation_dialog_themes_validated -ne 2" in build
    assert "[double]$Report.save_confirmation_dialog_edge_minimum_match -lt 0.995" in build
    for required_path in (
        "launcher\\Wpf\\BoundedNumericInput.cs",
        "launcher\\Wpf\\DuplicateCountWindow.xaml",
        "launcher\\Wpf\\DuplicateCountWindow.xaml.cs",
        "launcher\\Wpf\\BulkDeleteWindow.xaml",
        "launcher\\Wpf\\BulkDeleteWindow.xaml.cs",
        "launcher\\Wpf\\SaveConfirmationWindow.xaml",
        "launcher\\Wpf\\SaveConfirmationWindow.xaml.cs",
    ):
        assert f'"{required_path}"' in build
    for image in (
        "duplicate-count-light-100.png",
        "duplicate-count-dark-100.png",
        "bulk-delete-light-100.png",
        "bulk-delete-dark-100.png",
        "save-confirmation-light-100.png",
        "save-confirmation-dark-100.png",
    ):
        assert image in build

    unavailable_block = build.split(
        'elseif ($CaptureStatus -eq "unavailable") {', 1
    )[1].split("else {", 1)[0]
    assert (
        'throw "WPF pixel capture is required for a release build but is unavailable:'
        in unavailable_block
    )

    evidence_marker = (
        '$EvidenceDirectory = Join-Path $BuildWorkDirectory "wpf-layout-evidence"'
    )
    assert evidence_marker in build
    evidence_block = build.split(evidence_marker, 1)[1].split(
        "$SmokeSucceeded = $true", 1
    )[0]
    for evidence_name in (
        "light-default-tab1-100.png",
        "light-default-tab4-100.png",
        "dark-default-tab1-100.png",
        "dark-default-tab4-100.png",
        "combo-users-light-100.png",
        "combo-users-dark-100.png",
        "pal-picker-light-100.png",
        "pal-picker-dark-100.png",
        "pal-picker-tooltip-light-100.png",
        "pal-picker-tooltip-dark-100.png",
        "skill-picker-frame-light-100.png",
        "skill-picker-frame-dark-100.png",
        "bulk-delete-light-100.png",
        "bulk-delete-dark-100.png",
        "save-confirmation-light-100.png",
        "save-confirmation-dark-100.png",
    ):
        assert f'"{evidence_name}"' in evidence_block
    assert (
        "Copy-Item -LiteralPath "
        "(Join-Path $SmokeOutputDirectory $EvidenceName)" in evidence_block
    )
    assert (
        "-Destination (Join-Path $EvidenceDirectory $EvidenceName) -Force"
        in evidence_block
    )


def test_release_version_metadata_and_build_gate_are_consistent():
    version_info = (
        ROOT / "launcher" / "PalworldUIDPalEditor.version.txt"
    ).read_text(encoding="utf-8")
    build = (ROOT / "build_uid_editor.ps1").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "filevers=(2, 3, 3, 0)" in version_info
    assert "prodvers=(2, 3, 3, 0)" in version_info
    assert "StringStruct('FileVersion', '2.3.3.0')" in version_info
    assert "StringStruct('ProductVersion', '2.3.3.0')" in version_info

    assert "function Assert-ExecutableVersion" in build
    assert '$ApplicationVersion = "2.3.3"' in build
    assert "$Info.FileMajorPart" in build
    assert "$Info.ProductMajorPart" in build
    assert (
        "Assert-ExecutableVersion -Path $Executable "
        "-ExpectedVersion $ApplicationVersion" in build
    )
    assert (
        "Assert-ExecutableVersion -Path $GuiLauncherExecutable "
        "-ExpectedVersion $ApplicationVersion" in build
    )

    assert "--expected-plan-sha256 \"DRY_RUN_DUPLICATE_PLAN_SHA256\"" in readme
    assert readme.count("--new-instance-id \"DRY_RUN_NEW_INSTANCE_ID_") == 5
