from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
import tkinter as tk

import pytest

from tests.dynamic_importer import import_from


numeric_module = import_from("uid_pal_editor.numeric_editor")

BoundedNumericEditor = numeric_module.BoundedNumericEditor
NumericBounds = numeric_module.NumericBounds
make_numeric_bounds = numeric_module.make_numeric_bounds


def test_bounds_validate_range_resolution_and_finite_values() -> None:
    with pytest.raises(ValueError, match="minimum cannot exceed"):
        make_numeric_bounds(2, 1)
    with pytest.raises(ValueError, match="greater than zero"):
        make_numeric_bounds(0, 1, resolution=0)
    with pytest.raises(ValueError, match="finite"):
        make_numeric_bounds(0, float("inf"))
    with pytest.raises(ValueError, match="must be an integer"):
        make_numeric_bounds(0, 10, integer=True, resolution=0.5)


def test_integer_bounds_clamp_and_snap_without_float_rounding() -> None:
    bounds = make_numeric_bounds(1, 80, resolution=1)
    assert bounds.format(-5) == "1"
    assert bounds.format(100) == "80"
    assert bounds.format(40) == "40"
    with pytest.raises(ValueError, match="must be an integer"):
        bounds.coerce("1.5")


def test_signed_int64_text_endpoints_remain_exact() -> None:
    maximum = 9_223_372_036_854_775_807
    bounds = make_numeric_bounds(0, maximum)
    assert bounds.format(maximum) == str(maximum)
    assert bounds.position_for(maximum) == 1000.0
    assert bounds.value_for_position(1000) == Decimal(maximum)
    assert bounds.value_for_position(-1) == Decimal(0)


def test_decimal_resolution_keeps_three_places_and_clamps() -> None:
    bounds = make_numeric_bounds(0, 100, integer=False, resolution="0.001")
    assert bounds.format("1.2") == "1.200"
    assert bounds.format("1.2344") == "1.234"
    assert bounds.format("1.2345") == "1.235"
    assert bounds.format("999") == "100.000"


def test_position_mapping_is_normalized_and_snapped() -> None:
    bounds = make_numeric_bounds(0, 250_000, resolution=1)
    assert bounds.position_for(125_000) == pytest.approx(500)
    assert bounds.value_for_position(500) == Decimal(125_000)
    assert bounds.value_for_position(1001) == Decimal(250_000)


@pytest.fixture()
def tk_root() -> tk.Tk:
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - headless Linux CI
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def test_widget_string_api_clamps_and_preserves_exact_int64(tk_root: tk.Tk) -> None:
    maximum = 9_223_372_036_854_775_807
    editor = BoundedNumericEditor(tk_root, minimum=0, maximum=maximum)
    editor.set_text(str(maximum))
    assert editor.get_text() == str(maximum)
    editor.set_text(str(maximum + 1))
    assert editor.get_text() == str(maximum)
    editor.set_text("-10")
    assert editor.get_text() == "0"


def test_widget_decimal_text_keeps_hp_precision(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(
        tk_root,
        minimum=0,
        maximum=1000,
        integer=False,
        resolution="0.001",
    )
    editor.set_text("123.4")
    assert editor.get_text() == "123.400"
    editor.set_text("123.4567")
    assert editor.get_text() == "123.457"


def test_widget_empty_and_nonfinite_input_are_safe(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=1, maximum=80)
    editor.set_text("")
    assert editor.get_text() == ""
    editor.set_text("NaN")
    assert editor.get_text() == "1"
    editor.set_text("Infinity")
    assert editor.get_text() == "1"


def test_widget_configure_bounds_reclamps_and_enable_state(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=0, maximum=100)
    editor.set_text("75")
    editor.configure_bounds(maximum=50)
    assert editor.get_text() == "50"
    editor.set_enabled(False)
    assert not editor.is_enabled()
    assert editor.entry.instate(("disabled",))
    assert editor.scale.instate(("disabled",))
    editor.set_enabled(True)
    assert editor.is_enabled()


def test_widget_slider_uses_normalized_position(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=0, maximum=250_000)
    editor._on_scale("500")
    assert editor.get_text() == "125000"


def test_typed_text_is_clamped_and_invalid_commit_restores_last_value(
    tk_root: tk.Tk,
) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=1, maximum=80)
    editor._text_var.set("999")
    editor._on_key_release()
    assert editor.get_text() == "80"

    editor._text_var.set("not-a-number")
    editor._on_commit()
    assert editor.get_text() == "80"


def test_valid_typed_value_notifies_once_and_only_for_semantic_changes(
    tk_root: tk.Tk,
) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=1, maximum=80)
    notifications: list[str] = []
    editor.bind(
        "<<BoundedNumericChanged>>",
        lambda _event: notifications.append(editor.get_text()),
    )

    editor._text_var.set("25")
    editor._on_key_release()
    tk_root.update()
    assert notifications == ["25"]

    # Equivalent spelling and a repeated key callback do not change the
    # accepted numeric value, so neither may produce a second notification.
    editor._text_var.set("025")
    editor._on_key_release()
    editor._on_key_release()
    tk_root.update()
    assert notifications == ["25"]


def test_enter_and_focus_commit_do_not_duplicate_key_release_notification(
    tk_root: tk.Tk,
) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=1, maximum=80)
    notifications: list[str] = []
    editor.bind(
        "<<BoundedNumericChanged>>",
        lambda _event: notifications.append(editor.get_text()),
    )

    editor._text_var.set("40")
    editor._on_key_release()
    assert editor._on_commit(SimpleNamespace(keysym="Return")) == "break"
    editor._on_commit(SimpleNamespace(keysym="??"))
    tk_root.update()

    assert notifications == ["40"]


def test_focus_commit_without_key_release_notifies_for_real_change_only(
    tk_root: tk.Tk,
) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=1, maximum=80)
    notifications: list[str] = []
    editor.bind(
        "<<BoundedNumericChanged>>",
        lambda _event: notifications.append(editor.get_text()),
    )

    # This models a paste/IME update for which Tk did not deliver KeyRelease.
    editor._text_var.set("60")
    editor._on_commit(SimpleNamespace(keysym="??"))
    editor._on_commit(SimpleNamespace(keysym="??"))
    tk_root.update()
    assert notifications == ["60"]

    # A malformed spelling restores the same accepted value and must not emit.
    editor._text_var.set("not-a-number")
    editor._on_commit(SimpleNamespace(keysym="??"))
    tk_root.update()
    assert notifications == ["60"]


def test_slider_notifies_once_only_when_snapped_value_changes(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(tk_root, minimum=0, maximum=100)
    notifications: list[str] = []
    editor.bind(
        "<<BoundedNumericChanged>>",
        lambda _event: notifications.append(editor.get_text()),
    )

    editor._on_scale("500")
    editor._on_scale("500")
    tk_root.update()
    assert notifications == ["50"]


def test_bad_custom_formatter_falls_back_to_parseable_text(tk_root: tk.Tk) -> None:
    editor = BoundedNumericEditor(
        tk_root,
        minimum=0,
        maximum=100,
        formatter=lambda value: f"{value} HP",
    )
    editor.set_value(25)
    assert editor.get_text() == "25"
