from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from tests.dynamic_importer import import_from


picker_module = import_from("uid_pal_editor.pal_picker")

PalPickerDialog = picker_module.PalPickerDialog
build_pal_options = picker_module.build_pal_options
filter_pal_options = picker_module.filter_pal_options


class FakeCatalog:
    character_ids = frozenset(
        {"SheepBall", "Anubis", "NoLocalizedName", "Boss_InternalCopy"}
    )
    selectable_character_ids = frozenset(
        {"SheepBall", "Anubis", "NoLocalizedName"}
    )

    def __init__(self) -> None:
        self.metadata = {
            "sheepball": {
                "name": "Lamball",
                "name_ja_JP": "モコロン",
                "stats": {"zukan_index": 1},
                "elements": {"Normal": {}},
            },
            "anubis": {
                "name": "Anubis",
                "localized_names": {"ja-JP": "アヌビス"},
                "stats": {"zukan_index": 100},
                "elements": {"Earth": {}},
            },
            "nolocalizedname": {},
            "boss_internalcopy": {"name": "Internal Boss Copy"},
        }

    def character_data(self, character_id: str) -> dict[str, Any] | None:
        return self.metadata.get(character_id.casefold())

    def character_name(self, character_id: str) -> str | None:
        if character_id.casefold() == "nolocalizedname":
            return None
        metadata = self.character_data(character_id) or {}
        value = metadata.get("name")
        return str(value) if value else None


def test_builder_prefers_japanese_then_english_then_id() -> None:
    options = build_pal_options(FakeCatalog())
    by_id = {option.character_id: option for option in options}

    assert by_id["SheepBall"].display_name == "モコロン"
    assert by_id["SheepBall"].secondary_name == "Lamball"
    assert by_id["SheepBall"].detail == "図鑑No. 1 / 無属性"
    assert by_id["Anubis"].display_name == "アヌビス"
    assert by_id["Anubis"].secondary_name == "Anubis"
    assert by_id["NoLocalizedName"].display_name == "NoLocalizedName"


def test_explicit_japanese_map_is_case_insensitive_and_has_highest_priority() -> None:
    options = build_pal_options(
        FakeCatalog(), japanese_names={"SHEEPBALL": "モコロン（公式辞書）"}
    )
    sheep = next(option for option in options if option.character_id == "SheepBall")

    assert sheep.display_name == "モコロン（公式辞書）"
    assert sheep.english_name == "Lamball"


def test_filter_matches_japanese_english_id_detail_and_all_terms() -> None:
    options = build_pal_options(FakeCatalog())

    assert [item.character_id for item in filter_pal_options(options, "モコロン")] == [
        "SheepBall"
    ]
    assert [item.character_id for item in filter_pal_options(options, "lamball")] == [
        "SheepBall"
    ]
    assert [item.character_id for item in filter_pal_options(options, "sheep ball")] == [
        "SheepBall"
    ]
    assert [item.character_id for item in filter_pal_options(options, "図鑑 100")] == [
        "Anubis"
    ]


def test_current_id_is_retained_verbatim_and_nonselectable_values_are_current_only() -> None:
    known = build_pal_options(FakeCatalog(), current_id="sheepball")
    current_known = next(option for option in known if option.current)

    assert current_known.character_id == "sheepball"
    assert current_known.known is True
    assert known[0] is current_known

    internal_id = "Boss_InternalCopy"
    internal = build_pal_options(FakeCatalog(), current_id=internal_id)
    current_internal = next(option for option in internal if option.current)
    assert current_internal.character_id == internal_id
    assert current_internal.known is True
    assert "新規選択対象外" in current_internal.detail
    assert sum(item.character_id == internal_id for item in internal) == 1

    unknown_id = "FutureNamespace::FuturePal_001"
    unknown = build_pal_options(FakeCatalog(), current_id=unknown_id)
    current_unknown = next(option for option in unknown if option.current)

    assert current_unknown.character_id == unknown_id
    assert current_unknown.display_name == "不明なパル（現在値を保持）"
    assert current_unknown.known is False
    assert unknown[0] is current_unknown


def _tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")
    root.geometry("720x520+20+20")
    root.update_idletasks()
    return root


@dataclass(frozen=True)
class FakePalette:
    background: str = "#202020"
    surface: str = "#282828"
    field_background: str = "#181818"
    foreground: str = "#F5F5F5"
    field_foreground: str = "#F5F5F5"
    border: str = "#606060"
    selection_background: str = "#0067C0"
    selection_foreground: str = "#FFFFFF"
    draft_background: str = "#403900"
    draft_foreground: str = "#FFFFFF"
    warning_foreground: str = "#FFD966"


class FakeIconProvider:
    def __init__(self, master: Any) -> None:
        tk = pytest.importorskip("tkinter")
        self.image = tk.PhotoImage(master=master, width=2, height=2)
        self.requests: list[tuple[str, str]] = []

    def get(self, character_id: str, size: str = "list") -> Any:
        self.requests.append((character_id, size))
        return self.image


def test_dialog_tk_smoke_is_modal_searchable_icon_backed_and_returns_exact_id() -> None:
    root = _tk_root()
    chosen: list[str] = []
    applied: list[tuple[Any, Any]] = []
    icons = FakeIconProvider(root)
    try:
        dialog = PalPickerDialog(
            root,
            FakeCatalog(),
            current_id="sheepball",
            on_select=chosen.append,
            icon_provider=icons,
            palette=FakePalette(),
            theme_applier=lambda widget, palette: applied.append((widget, palette)),
        )
        root.update()

        assert root.grab_current() is dialog
        assert applied and applied[0][0] is dialog
        assert set(icons.requests) == {
            ("sheepball", "list"),
            ("Anubis", "list"),
            ("NoLocalizedName", "list"),
        }
        selected = dialog._selected_option()
        assert selected is not None
        assert selected.character_id == "sheepball"
        assert int(dialog.tree.column("#0", "width")) >= 96
        assert int(
            float(dialog.tree.tk.call("ttk::style", "lookup", "PalPicker.Treeview", "-rowheight"))
        ) >= 72
        selected_iid = dialog.tree.selection()[0]
        assert "current" in dialog.tree.item(selected_iid, "tags")

        dialog.search_var.set("アヌビス")
        dialog._on_search()
        rows = dialog.tree.get_children()
        assert len(rows) == 1
        assert dialog.tree.item(rows[0], "values")[3] == "Anubis"
        dialog.tree.selection_set(rows[0])
        dialog._on_tree_select()
        dialog.accept()

        assert chosen == ["Anubis"]
        assert dialog.result == "Anubis"
        assert root.grab_current() is None
    finally:
        for child in root.winfo_children():
            child.destroy()
        root.destroy()


def test_dialog_cancel_does_not_call_selection_callback_and_unknown_is_visible() -> None:
    root = _tk_root()
    chosen: list[str] = []
    unknown_id = "FutureNamespace::Pal_From_1_1"
    try:
        dialog = PalPickerDialog(
            root,
            FakeCatalog(),
            current_id=unknown_id,
            on_select=chosen.append,
            icon_provider=FakeIconProvider(root),
        )
        root.update()

        option = dialog._selected_option()
        assert option is not None
        assert option.character_id == unknown_id
        assert option.known is False
        row = dialog.tree.selection()[0]
        assert "unknown" in dialog.tree.item(row, "tags")
        assert dialog.tree.bind("<Double-1>")

        dialog.cancel()
        assert chosen == []
        assert dialog.result is None
    finally:
        for child in root.winfo_children():
            child.destroy()
        root.destroy()


def test_dialog_high_dpi_headings_footer_and_screen_bounds() -> None:
    tk = pytest.importorskip("tkinter")
    from tkinter import font as tkfont

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkを初期化できない環境です: {exc}")
    root.withdraw()
    root.tk.call("tk", "scaling", 2.0)
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    root.geometry(
        f"400x300+{max(0, screen_width - 430)}+{max(0, screen_height - 350)}"
    )
    root.deiconify()
    root.update()
    dialog = PalPickerDialog(
        root,
        FakeCatalog(),
        current_id="FutureNamespace::Pal_With_A_Very_Long_Character_ID_1234567890",
        on_select=lambda _character_id: None,
        icon_provider=FakeIconProvider(root),
    )
    root.update()
    dialog.update()
    try:
        heading_font = tkfont.nametofont("TkHeadingFont", root=root)
        for column, heading in (
            ("#0", "アイコン"),
            ("name", "パル名"),
            ("english", "英語名"),
            ("detail", "属性・図鑑"),
            ("id", "CharacterID"),
            ("state", "状態"),
        ):
            assert int(dialog.tree.column(column, "width")) >= (
                heading_font.measure(heading) + 18
            )

        def descendants(widget: Any):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        selection_label = next(
            widget
            for widget in descendants(dialog)
            if widget.winfo_class() == "TLabel"
            and str(widget.cget("textvariable")) == str(dialog.selection_var)
        )
        wraplength = int(float(selection_label.cget("wraplength") or 0))
        assert (
            selection_label.winfo_width() + 1 >= selection_label.winfo_reqwidth()
            or 0 < wraplength <= selection_label.winfo_width()
        )
        for button in (dialog.cancel_button, dialog.accept_button):
            assert button.winfo_width() + 1 >= button.winfo_reqwidth()

        x, y = dialog.winfo_rootx(), dialog.winfo_rooty()
        assert 0 <= x and x + dialog.winfo_width() <= screen_width
        assert 0 <= y and y + dialog.winfo_height() <= screen_height
    finally:
        dialog.cancel()
        root.destroy()
