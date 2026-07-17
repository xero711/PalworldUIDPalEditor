from __future__ import annotations

from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


catalog_module = import_from("uid_pal_editor.catalog")
picker_module = import_from("uid_pal_editor.skill_picker")

GameDataCatalog = catalog_module.GameDataCatalog
SkillMultiPicker = picker_module.SkillMultiPicker
SkillOption = picker_module.SkillOption
build_skill_options = picker_module.build_skill_options
filter_skill_options = picker_module.filter_skill_options
make_unique_option_labels = picker_module.make_unique_option_labels
option_for_skill_id = picker_module.option_for_skill_id
save_skill_id = picker_module.save_skill_id
skill_identity = picker_module.skill_identity


ROOT = Path(__file__).resolve().parents[3]
GAME_DATA = ROOT / "resources" / "game_data"


def _catalog() -> GameDataCatalog:
    return GameDataCatalog(
        character_ids=frozenset({"TestPal", "OtherPal"}),
        passive_skill_ids=frozenset(
            {"VisiblePassive", "HiddenPassive", "SamePassiveA", "SamePassiveB"}
        ),
        active_skill_ids=frozenset(
            {
                "AirCanon",
                "SameMoveA",
                "SameMoveB",
                "CompatibleStrike",
                "HiddenStrike",
            }
        ),
        passive_skill_names={
            "VisiblePassive": "Visible Passive",
            "HiddenPassive": "Hidden Passive",
            "SamePassiveA": "Same Passive",
            "SamePassiveB": "Same Passive",
        },
        active_skill_names={
            "AirCanon": "Air Cannon",
            "SameMoveA": "Twin Move",
            "SameMoveB": "Twin Move",
            "HiddenStrike": "Hidden Strike",
            "CompatibleStrike": "Compatible Strike",
        },
        passive_skill_metadata={
            "VisiblePassive": {
                "name": "Visible Passive",
                "name_ja": "表示パッシブ",
                "description": "Work Speed +20%",
                "description_ja": "作業速度 +20%",
                "rank": 2,
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
            },
            "HiddenPassive": {
                "name": "Hidden Passive",
                "rank": 1,
                "category": "EPalPassiveCategory::SortNotDisplayable",
            },
            "SamePassiveA": {
                "name": "Same Passive",
                "rank": 1,
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_pal": True,
            },
            "SamePassiveB": {
                "name": "Same Passive",
                "rank": 2,
                "category": "EPalPassiveCategory::SortDisplayable",
                "add_rare_pal": True,
            },
        },
        active_skill_metadata={
            "AirCanon": {
                "name": "Air Cannon",
                "name_ja_JP": "エアーキャノン",
                "description": "Compressed air attack",
                "description_ja": "圧縮空気を発射する",
                "element": "Normal",
                "power": 40,
                "cooldown": 2.0,
            },
            "SameMoveA": {
                "name": "Twin Move",
                "element": "Fire",
                "power": 80,
                "cooldown": 4.0,
            },
            "SameMoveB": {
                "name": "Twin Move",
                "element": "Water",
                "power": 90,
                "cooldown": 5.0,
            },
            "HiddenStrike": {
                "name": "Hidden Strike",
                "element": "Dark",
                "power": 100,
                "cooldown": 6.0,
            },
            "CompatibleStrike": {
                "name": "Compatible Strike",
                "element": "Earth",
                "power": 70,
                "cooldown": 3.0,
            },
        },
        learnsets={
            "TestPal": (
                {
                    "WazaID": "EPalWazaID::AirCanon",
                    "source": "levelup",
                    "level": 7,
                },
                {"WazaID": "SameMoveA", "source": "egg"},
                {"WazaID": "SameMoveB", "source": "egg"},
                {"WazaID": "CompatibleStrike", "source": "levelup", "level": 15},
            ),
            "OtherPal": (
                {"WazaID": "HiddenStrike", "source": "levelup", "level": 20},
            ),
        },
        selectable_character_ids=frozenset({"TestPal", "OtherPal"}),
        displayable_passive_ids=frozenset(
            {"VisiblePassive", "SamePassiveA", "SamePassiveB"}
        ),
    )


def test_save_id_and_identity_never_depend_on_display_labels() -> None:
    assert save_skill_id("passive_skills", "Prefix::Runner") == "Runner"
    assert save_skill_id("active_skills", "AirCanon") == "EPalWazaID::AirCanon"
    assert save_skill_id(
        "mastered_skills", "EPalWazaID::AirCanon"
    ) == "EPalWazaID::AirCanon"
    assert skill_identity("active_skills", "aircanon") == skill_identity(
        "active_skills", "EPalWazaID::AirCanon"
    )
    with pytest.raises(ValueError, match="未対応"):
        save_skill_id("not_a_skill_field", "Anything")


def test_passive_candidates_never_expose_internal_ids() -> None:
    catalog = _catalog()

    ordinary = build_skill_options(catalog, "passive_skills")
    advanced = build_skill_options(
        catalog, "passive_skills", include_internal=True
    )

    assert {option.asset_id for option in ordinary} == {
        "VisiblePassive",
        "SamePassiveA",
        "SamePassiveB",
    }
    assert {option.asset_id for option in advanced} == {
        "VisiblePassive",
        "SamePassiveA",
        "SamePassiveB",
    }
    assert "HiddenPassive" not in {option.asset_id for option in advanced}
    localized = next(
        option for option in ordinary if option.asset_id == "VisiblePassive"
    )
    assert localized.name == "表示パッシブ"
    assert "作業速度 +20%" in localized.detail


def test_active_candidates_include_only_character_compatible_ids_and_context() -> None:
    options = build_skill_options(
        _catalog(),
        "active_skills",
        character_id="TestPal",
        mastered_ids=("EPalWazaID::AirCanon",),
    )

    assert len(options) == 4
    assert "HiddenStrike" not in {option.asset_id for option in options}
    air = next(option for option in options if option.asset_id == "AirCanon")
    assert air.save_id == "EPalWazaID::AirCanon"
    assert air.name == "エアーキャノン"
    assert "無属性" in air.detail
    assert "威力 40" in air.detail
    assert "CT 2秒" in air.detail
    assert "習得済み" in air.detail
    assert "Lv7習得" in air.detail


def test_duplicate_display_names_get_unique_labels_without_parsing_ids() -> None:
    options = build_skill_options(
        _catalog(), "active_skills", character_id="TestPal"
    )
    twins = [option for option in options if option.name == "Twin Move"]

    assert len(twins) == 2
    assert len({option.label for option in twins}) == 2
    assert all(option.asset_id in option.label for option in twins)
    assert {option.save_id for option in twins} == {
        "EPalWazaID::SameMoveA",
        "EPalWazaID::SameMoveB",
    }

    deliberately_colliding = make_unique_option_labels(
        (
            SkillOption("A", "A", "Same"),
            SkillOption("B", "B", "same"),
        )
    )
    assert len({item.label.casefold() for item in deliberately_colliding}) == 2


def test_filter_searches_localized_name_id_description_and_metadata() -> None:
    options = build_skill_options(
        _catalog(), "active_skills", character_id="TestPal"
    )

    assert [item.asset_id for item in filter_skill_options(options, "エアー")] == [
        "AirCanon"
    ]
    assert [item.asset_id for item in filter_skill_options(options, "aircanon")] == [
        "AirCanon"
    ]
    assert [item.asset_id for item in filter_skill_options(options, "圧縮 空気")] == [
        "AirCanon"
    ]
    assert {item.asset_id for item in filter_skill_options(options, "威力")} == {
        "AirCanon",
        "CompatibleStrike",
        "SameMoveA",
        "SameMoveB",
    }


def test_active_candidates_fail_closed_without_a_known_character() -> None:
    catalog = _catalog()

    assert build_skill_options(catalog, "active_skills") == ()
    assert build_skill_options(
        catalog, "mastered_skills", character_id="FuturePal"
    ) == ()
    assert {
        option.asset_id
        for option in build_skill_options(
            catalog, "active_skills", character_id="OtherPal"
        )
    } == {"HiddenStrike"}


def test_existing_hidden_and_unknown_values_are_described_and_retained_exactly() -> None:
    catalog = _catalog()
    hidden = option_for_skill_id(catalog, "passive_skills", "HiddenPassive")
    unknown_id = "FutureNamespace::FuturePassive"
    unknown = option_for_skill_id(catalog, "passive_skills", unknown_id)

    assert hidden.known is True
    assert hidden.displayable is False
    assert "内部・特殊" in hidden.detail
    assert unknown.known is False
    assert unknown.name == "不明なスキル（保持）"
    assert unknown.save_id == unknown_id


def test_picker_rejects_direct_incompatible_add_but_preserves_existing_exactly() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(root, field="active_skills", max_items=3)
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        existing = "FutureNamespace::Exact_CASE"
        picker.set_ids((existing, "EPalWazaID::HiddenStrike"))

        incompatible = option_for_skill_id(
            _catalog(), "active_skills", "EPalWazaID::HiddenStrike"
        )
        assert picker._append_option(incompatible) is False
        assert "使用可能と確認できない" in picker.message_var.get()
        assert picker.get_ids() == [existing, "EPalWazaID::HiddenStrike"]
        rows = [
            picker.tree.item(item, "values")
            for item in picker.tree.get_children()
        ]
        assert rows[0][2] == existing
        assert "候補外の既存値" in rows[1][1]
    finally:
        root.destroy()


def test_bundled_catalog_builds_expected_picker_candidate_counts() -> None:
    catalog = catalog_module.load_game_data_catalog(GAME_DATA)

    assert len(build_skill_options(catalog, "passive_skills")) == 115
    assert len(
        build_skill_options(catalog, "passive_skills", include_internal=True)
    ) == 115
    active = build_skill_options(
        catalog, "active_skills", character_id="Anubis"
    )
    expected = catalog.active_skill_ids_for_character("Anubis")
    assert {option.asset_id for option in active} == expected
    assert len(active) < len(catalog.active_skill_ids)
    assert len({option.label.casefold() for option in active}) == len(active)


def _tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")
    root.withdraw()
    return root


def test_skill_picker_tk_smoke_preserves_values_and_rejects_typed_ids() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(
            root, field="passive_skills", max_items=4
        )
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        original = ["HiddenPassive", "FutureNamespace::FuturePassive"]
        picker.set_ids(original)
        root.update_idletasks()

        assert picker.get_ids() == original
        rows = [picker.tree.item(item, "values") for item in picker.tree.get_children()]
        assert rows[0][0] == "Hidden Passive"
        assert rows[1][0] == "不明なスキル（保持）"
        assert rows[1][2] == "FutureNamespace::FuturePassive"
        assert "Hidden Passive" not in tuple(picker.combo.cget("values"))

        picker.choice_var.set("TypedFutureID")
        picker._refresh_combo_values()
        picker._on_add()
        assert picker.get_ids() == original
        assert "入力文字はIDとして保存されません" in picker.message_var.get()

        picker.choice_var.set("")
        picker._refresh_combo_values()
        available = tuple(picker.combo.cget("values"))
        chosen_label = next(label for label in available if "表示パッシブ" in label)
        picker.choice_var.set(chosen_label)
        picker._on_add()
        assert picker.get_ids() == [
            "HiddenPassive",
            "FutureNamespace::FuturePassive",
            "VisiblePassive",
        ]
    finally:
        root.destroy()


@pytest.mark.parametrize(
    "query",
    (
        "AirCanon",
        "EPalWazaID::AirCanon",
        "エアー",
    ),
)
def test_skill_picker_tk_adds_an_unambiguous_search_or_catalog_id(query: str) -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(root, field="active_skills", max_items=3)
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        picker.set_ids([])

        picker.choice_var.set(query)
        picker._refresh_combo_values()
        assert len(tuple(picker.combo.cget("values"))) == 1
        assert str(picker.add_button.cget("state")) == "normal"

        assert picker._on_return_key(None) == "break"
        assert picker.get_ids() == ["EPalWazaID::AirCanon"]
    finally:
        root.destroy()


def test_skill_picker_tk_ambiguous_search_never_guesses() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(root, field="active_skills", max_items=3)
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        picker.set_ids([])

        picker.choice_var.set("Twin Move")
        picker._refresh_combo_values()
        assert len(tuple(picker.combo.cget("values"))) == 2
        assert str(picker.add_button.cget("state")) == "disabled"

        picker._on_add()
        assert picker.get_ids() == []
        assert "候補が2件" in picker.message_var.get()
    finally:
        root.destroy()


def test_skill_picker_tk_full_list_replaces_selected_row_without_exceeding_limit() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(root, field="active_skills", max_items=3)
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        picker.set_ids(
            [
                "EPalWazaID::AirCanon",
                "EPalWazaID::SameMoveA",
                "EPalWazaID::SameMoveB",
            ]
        )

        picker.choice_var.set("CompatibleStrike")
        picker._refresh_combo_values()
        assert str(picker.add_button.cget("state")) == "disabled"
        assert "入れ替える既存行" in picker.message_var.get()

        picker.tree.selection_set("skill-1")
        picker._on_tree_selection()
        assert str(picker.add_button.cget("state")) == "normal"
        assert str(picker.add_button.cget("text")) == "選択行と入れ替え"

        picker._on_add()
        assert picker.get_ids() == [
            "EPalWazaID::AirCanon",
            "EPalWazaID::CompatibleStrike",
            "EPalWazaID::SameMoveB",
        ]
        assert len(picker.get_ids()) == 3
        assert "入れ替えました" in picker.message_var.get()
        root.update_idletasks()
        root.update()
        assert "入れ替えました" in picker.message_var.get()
    finally:
        root.destroy()


def test_skill_picker_tk_readonly_explains_why_mutation_is_disabled() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(root, field="mastered_skills", max_items=None)
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        picker.set_ids([])
        picker.choice_var.set("AirCanon")
        picker._refresh_combo_values()

        picker.set_enabled(False)
        picker._on_add()
        picker._on_return_key(None)
        assert picker.get_ids() == []
        assert "読み取り専用" in picker.message_var.get()
        assert str(picker.add_button.cget("state")) == "disabled"
    finally:
        root.destroy()


def test_skill_picker_tk_internal_toggle_limits_reorder_remove_and_disable() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(
            root, field="active_skills", max_items=3
        )
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog(), "TestPal")
        picker.set_ids(
            [
                "EPalWazaID::AirCanon",
                "EPalWazaID::SameMoveA",
                "EPalWazaID::SameMoveB",
            ]
        )
        root.update_idletasks()

        extra = option_for_skill_id(
            _catalog(), "active_skills", "EPalWazaID::CompatibleStrike"
        )
        assert picker._append_option(extra) is False
        assert "最大3件" in picker.message_var.get()
        assert len(picker.get_ids()) == 3

        duplicate = option_for_skill_id(
            _catalog(), "active_skills", "aircanon"
        )
        picker.set_ids(picker.get_ids()[:2])
        assert picker._append_option(duplicate) is False
        assert "重複" in picker.message_var.get()

        picker.tree.selection_set("skill-1")
        picker._on_up()
        assert picker.get_ids() == [
            "EPalWazaID::SameMoveA",
            "EPalWazaID::AirCanon",
        ]
        picker._on_remove()
        assert picker.get_ids() == ["EPalWazaID::AirCanon"]

        picker.set_enabled(False)
        assert str(picker.combo.cget("state")) == "disabled"
        assert str(picker.add_button.cget("state")) == "disabled"
        assert str(picker.remove_button.cget("state")) == "disabled"
    finally:
        root.destroy()


def test_passive_picker_tk_never_exposes_internal_candidates() -> None:
    root = _tk_root()
    try:
        picker = SkillMultiPicker(
            root, field="passive_skills", max_items=4
        )
        picker.pack(fill="both", expand=True)
        picker.set_catalog(_catalog())
        picker.choice_var.set("")
        picker._refresh_combo_values()
        ordinary = tuple(picker.combo.cget("values"))
        assert not any("Hidden Passive" in label for label in ordinary)

        duplicate_name_label = next(
            label for label in ordinary if "Same Passive [" in label
        )
        picker.choice_var.set(duplicate_name_label)
        # Refiltering an already selected presentation label must not lose its
        # authoritative label-to-ID mapping.
        picker._refresh_combo_values()
        picker._on_add()
        assert picker.get_ids()[0] in {"SamePassiveA", "SamePassiveB"}

        picker.internal_var.set(True)
        picker._on_internal_changed()
        advanced = tuple(picker.combo.cget("values"))
        assert picker.internal_var.get() is False
        assert not picker.internal_check.winfo_ismapped()
        assert not any("Hidden Passive" in label for label in advanced)
        assert set(advanced) == set(
            label for label in ordinary if label != duplicate_name_label
        )
    finally:
        root.destroy()


def test_picker_rejects_unsafe_limits_but_preserves_preexisting_overflow() -> None:
    root = _tk_root()
    try:
        with pytest.raises(ValueError, match="安全な上限は4件"):
            SkillMultiPicker(root, field="passive_skills", max_items=5)
        with pytest.raises(ValueError, match="安全な上限は3件"):
            SkillMultiPicker(root, field="active_skills", max_items=4)

        picker = SkillMultiPicker(root, field="passive_skills", max_items=4)
        existing = ["Existing1", "Existing2", "Existing3", "Existing4", "Existing5"]
        picker.set_ids(existing)
        assert picker.get_ids() == existing
        assert "既存値を保持" in picker.count_var.get()
    finally:
        root.destroy()


def test_skill_picker_high_dpi_keeps_headings_controls_and_all_columns_accessible() -> None:
    tk = pytest.importorskip("tkinter")
    from tkinter import font as tkfont

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")
    root.withdraw()
    # Tk uses about 4/3 at Windows 100%; 8/3 represents true 200% scaling.
    root.tk.call("tk", "scaling", 8.0 / 3.0)
    root.geometry("520x520+0+0")
    picker = SkillMultiPicker(root, field="passive_skills", max_items=4)
    picker.pack(fill="both", expand=True)
    long_id = "FutureNamespace::LongPassiveSkillIdentifier_ABCDEFGHIJKLMN"
    picker.set_ids(
        (
            long_id,
            "FutureNamespace::SecondPassive",
            "FutureNamespace::ThirdPassive",
            "FutureNamespace::FourthPassive",
        )
    )
    picker.message_var.set(
        "候補一覧からスキルを選択してください。入力文字はIDとして保存されません。"
    )
    root.deiconify()
    root.update_idletasks()
    root.update()
    try:
        heading_font = tkfont.nametofont("TkHeadingFont", root=root)
        for column, heading in (
            ("name", "表示名"),
            ("detail", "補足"),
            ("id", "ID"),
        ):
            assert int(picker.tree.column(column, "width")) >= (
                heading_font.measure(heading) + 18
            )
            assert not bool(picker.tree.column(column, "stretch"))

        body_font = tkfont.nametofont("TkDefaultFont", root=root)
        assert int(picker.tree.column("id", "width")) >= (
            body_font.measure(long_id) + 18
        )
        first_row = picker.tree.bbox("skill-0")
        assert first_row
        assert first_row[3] >= body_font.metrics("linespace")

        before_scroll = picker.tree.xview()
        picker.tree.xview_moveto(1.0)
        root.update_idletasks()
        after_scroll = picker.tree.xview()
        assert before_scroll != after_scroll
        assert getattr(picker.tree, "_uid_editor_own_scroll", False) is True

        for button in (
            picker.add_button,
            picker.remove_button,
            picker.up_button,
            picker.down_button,
        ):
            assert button.winfo_width() + 1 >= button.winfo_reqwidth()

        message_label = next(
            widget
            for widget in picker.winfo_children()
            if widget.winfo_class() == "TLabel"
            and str(widget.cget("textvariable")) == str(picker.message_var)
        )
        wraplength = int(float(message_label.cget("wraplength") or 0))
        assert (
            message_label.winfo_width() + 1 >= message_label.winfo_reqwidth()
            or 0 < wraplength <= message_label.winfo_width()
        )
        assert message_label.winfo_height() + 1 >= message_label.winfo_reqheight()

        assert picker.count_label.master is picker
        assert int(picker.count_label.grid_info()["row"]) == 5
        assert picker.count_label.winfo_width() + 1 >= picker.count_label.winfo_reqwidth()
    finally:
        root.destroy()


def test_skill_picker_measures_long_display_names_for_horizontal_scrolling() -> None:
    from tkinter import font as tkfont

    root = _tk_root()
    root.tk.call("tk", "scaling", 8.0 / 3.0)
    root.geometry("520x520+0+0")
    long_name = "とても長い日本語表示名" * 5
    catalog = GameDataCatalog(
        character_ids=frozenset({"TestPal"}),
        passive_skill_ids=frozenset(),
        active_skill_ids=frozenset({"LongNameSkill"}),
        active_skill_names={"LongNameSkill": long_name},
        active_skill_metadata={
            "LongNameSkill": {
                "name_ja_JP": long_name,
                "element": "Fire",
                "power": 100,
                "cooldown": 10,
            }
        },
    )
    picker = SkillMultiPicker(root, field="active_skills", max_items=3)
    picker.pack(fill="both", expand=True)
    picker.set_catalog(catalog, "TestPal")
    picker.set_ids(("EPalWazaID::LongNameSkill",))
    root.deiconify()
    root.update_idletasks()
    root.update()
    try:
        body_font = tkfont.nametofont("TkDefaultFont", root=root)
        assert int(picker.tree.column("name", "width")) >= (
            body_font.measure(long_name) + 18
        )
        assert not bool(picker.tree.column("name", "stretch"))
        before_scroll = picker.tree.xview()
        picker.tree.xview_moveto(1.0)
        root.update_idletasks()
        assert picker.tree.xview() != before_scroll
    finally:
        root.destroy()
