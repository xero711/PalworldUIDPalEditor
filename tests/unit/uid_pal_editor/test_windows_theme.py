from __future__ import annotations

import ctypes
from typing import Any

import pytest

from uid_pal_editor import windows_theme


@pytest.mark.parametrize(
    ("registry_value", "expected"),
    [(1, True), (0, False), ("1", True), ("0", False), (None, True), ("bad", True)],
)
def test_apps_use_light_theme_defaults_safely(
    monkeypatch: pytest.MonkeyPatch,
    registry_value: Any,
    expected: bool,
) -> None:
    monkeypatch.setattr(
        windows_theme,
        "_read_registry_value",
        lambda _path, _name: registry_value,
    )
    assert windows_theme.read_apps_use_light_theme() is expected


@pytest.mark.parametrize(
    ("flags", "expected"),
    [(126, False), (127, True), ("126", False), ("127", True)],
)
def test_high_contrast_registry_fallback_tests_low_bit(
    monkeypatch: pytest.MonkeyPatch,
    flags: Any,
    expected: bool,
) -> None:
    monkeypatch.setattr(windows_theme, "_query_high_contrast_via_spi", lambda: None)
    monkeypatch.setattr(
        windows_theme,
        "_read_registry_value",
        lambda _path, _name: flags,
    )
    assert windows_theme.is_high_contrast_enabled() is expected


def test_high_contrast_spi_result_has_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_theme, "_query_high_contrast_via_spi", lambda: False)
    monkeypatch.setattr(
        windows_theme,
        "_read_registry_value",
        lambda _path, _name: 127,
    )
    assert windows_theme.is_high_contrast_enabled() is False


@pytest.mark.parametrize(("flags", "expected"), [(0, False), (1, True)])
def test_high_contrast_spi_wrapper_reads_structure_flags(
    monkeypatch: pytest.MonkeyPatch,
    flags: int,
    expected: bool,
) -> None:
    class FakeUser32:
        def SystemParametersInfoW(
            self,
            action: int,
            size: int,
            payload: Any,
            _update: int,
        ) -> int:
            assert action == windows_theme.SPI_GETHIGHCONTRAST
            assert size == ctypes.sizeof(windows_theme._HIGHCONTRASTW)
            high_contrast = ctypes.cast(
                payload,
                ctypes.POINTER(windows_theme._HIGHCONTRASTW),
            )
            high_contrast.contents.dwFlags = flags
            return 1

    monkeypatch.setattr(windows_theme, "_get_user32", lambda: FakeUser32())
    assert windows_theme._query_high_contrast_via_spi() is expected


@pytest.mark.parametrize(
    ("apps_light", "high_contrast", "expected_mode"),
    [
        (True, False, "light"),
        (False, False, "dark"),
        (True, True, "high_contrast"),
        (False, True, "high_contrast"),
    ],
)
def test_detect_windows_theme(
    monkeypatch: pytest.MonkeyPatch,
    apps_light: bool,
    high_contrast: bool,
    expected_mode: str,
) -> None:
    monkeypatch.setattr(windows_theme, "read_apps_use_light_theme", lambda: apps_light)
    monkeypatch.setattr(windows_theme, "is_high_contrast_enabled", lambda: high_contrast)
    state = windows_theme.detect_windows_theme()
    assert state.mode == expected_mode
    assert state.apps_use_light_theme is apps_light
    assert state.high_contrast is high_contrast
    assert state.is_dark is (expected_mode == "dark")


def test_colorref_conversion_uses_windows_bgr_order() -> None:
    assert windows_theme._colorref_to_hex(0x00332211) == "#112233"


def test_get_windows_system_colors_uses_per_color_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeUser32:
        def GetSysColor(self, index: int) -> int:
            if index == windows_theme._SYSTEM_COLOR_INDICES["border"]:
                raise OSError("unsupported")
            return 0x00332211 + index

    monkeypatch.setattr(windows_theme, "_get_user32", lambda: FakeUser32())
    colors = windows_theme.get_windows_system_colors()
    assert colors["window"] == windows_theme._colorref_to_hex(0x00332216)
    assert colors["border"] == windows_theme._FALLBACK_SYSTEM_COLORS["border"]


def _test_system_colors() -> dict[str, str]:
    return {
        "window": "#010101",
        "window_text": "#F1F1F1",
        "highlight": "#123456",
        "highlight_text": "#FEDCBA",
        "button_face": "#020202",
        "border": "#333333",
        "gray_text": "#777777",
        "button_text": "#E1E1E1",
        "info_text": "#101010",
        "info_background": "#FAEABC",
    }


def test_high_contrast_palette_uses_only_system_semantics() -> None:
    state = windows_theme.WindowsThemeState("high_contrast", True, True)
    colors = _test_system_colors()
    palette = windows_theme.build_palette(state, system_colors=colors)
    assert palette.background == colors["button_face"]
    assert palette.field_background == colors["window"]
    assert palette.foreground == colors["button_text"]
    assert palette.field_foreground == colors["window_text"]
    assert palette.button_active_foreground == colors["highlight_text"]
    assert palette.warning_foreground == colors["window_text"]
    assert palette.selection_background == colors["highlight"]
    assert palette.selection_foreground == colors["highlight_text"]
    assert palette.draft_background == colors["highlight"]
    assert palette.draft_foreground == colors["highlight_text"]


def test_dark_palette_keeps_windows_accent_selection() -> None:
    state = windows_theme.WindowsThemeState("dark", False, False)
    colors = _test_system_colors()
    palette = windows_theme.build_palette(state, system_colors=colors)
    assert palette.background == "#202020"
    assert palette.foreground == "#F5F5F5"
    assert palette.selection_background == colors["highlight"]
    assert palette.selection_foreground == colors["highlight_text"]


def test_light_palette_uses_windows_system_fields_and_info_colors() -> None:
    state = windows_theme.WindowsThemeState("light", True, False)
    colors = _test_system_colors()
    palette = windows_theme.build_palette(state, system_colors=colors)
    assert palette.background == colors["button_face"]
    assert palette.field_background == colors["window"]
    assert palette.draft_background == colors["info_background"]
    assert palette.draft_foreground == colors["info_text"]


class _FakeTkWindow:
    def __init__(self, hwnd: int = 1234) -> None:
        self.hwnd = hwnd
        self.updated = False

    def update_idletasks(self) -> None:
        self.updated = True

    def winfo_id(self) -> int:
        return self.hwnd


class _FakeTkInterpreter:
    def __init__(self, frame: str) -> None:
        self.frame = frame
        self.calls: list[tuple[str, str, str]] = []

    def call(self, *args: str) -> str:
        self.calls.append(args)
        return self.frame


class _FakeTkToplevel(_FakeTkWindow):
    def __init__(self, *, child_hwnd: int, frame_hwnd: int) -> None:
        super().__init__(child_hwnd)
        self.tk = _FakeTkInterpreter(hex(frame_hwnd))
        self._w = "."


class _FakeDwmApi:
    def __init__(self, results: dict[int, int]) -> None:
        self.results = results
        self.attributes: list[int] = []
        self.enabled_values: list[int] = []

    def DwmSetWindowAttribute(
        self,
        _hwnd: Any,
        attribute: int,
        value: Any,
        _size: int,
    ) -> int:
        self.attributes.append(attribute)
        self.enabled_values.append(
            ctypes.cast(value, ctypes.POINTER(ctypes.c_int)).contents.value
        )
        return self.results.get(attribute, 1)


def test_dark_title_bar_uses_current_attribute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _FakeDwmApi({windows_theme.DWMWA_USE_IMMERSIVE_DARK_MODE: 0})
    monkeypatch.setattr(windows_theme, "_get_dwmapi", lambda: api)
    window = _FakeTkWindow()
    assert windows_theme.apply_dark_title_bar(window, True) is True
    assert window.updated is True
    assert api.attributes == [windows_theme.DWMWA_USE_IMMERSIVE_DARK_MODE]
    assert api.enabled_values == [1]


def test_window_handle_prefers_native_tk_wrapper_hwnd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _FakeTkToplevel(child_hwnd=0x1111, frame_hwnd=0x2222)
    monkeypatch.setattr(windows_theme, "_get_user32", lambda: None)

    assert windows_theme._window_handle(window) == 0x2222
    assert window.tk.calls == [("wm", "frame", ".")]


def test_window_handle_uses_parent_of_tk_child_as_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeUser32:
        def GetParent(self, _child: Any) -> int:
            return 0x3333

    window = _FakeTkWindow(hwnd=0x1111)
    monkeypatch.setattr(windows_theme, "_get_user32", lambda: FakeUser32())

    assert windows_theme._window_handle(window) == 0x3333


def test_dark_title_bar_falls_back_to_old_windows_10_attribute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _FakeDwmApi(
        {windows_theme.DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1: 0}
    )
    monkeypatch.setattr(windows_theme, "_get_dwmapi", lambda: api)
    assert windows_theme.apply_dark_title_bar(1234, False) is True
    assert api.attributes == [
        windows_theme.DWMWA_USE_IMMERSIVE_DARK_MODE,
        windows_theme.DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
    ]
    assert api.enabled_values == [0, 0]


@pytest.mark.parametrize("window", [None, 0, -1, True, object()])
def test_dark_title_bar_invalid_or_unsupported_is_nonfatal(
    monkeypatch: pytest.MonkeyPatch,
    window: Any,
) -> None:
    monkeypatch.setattr(windows_theme, "_get_dwmapi", lambda: None)
    assert windows_theme.apply_dark_title_bar(window, True) is False


def test_title_bar_theme_does_not_force_high_contrast_dark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[bool] = []
    monkeypatch.setattr(
        windows_theme,
        "apply_dark_title_bar",
        lambda _window, dark: requested.append(dark) or True,
    )
    state = windows_theme.WindowsThemeState("high_contrast", False, True)
    assert windows_theme.apply_title_bar_theme(1234, state) is False
    assert requested == []
