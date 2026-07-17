"""Best-effort Windows colour-theme helpers for the Tk GUI.

The module intentionally depends only on the Python standard library.  Every
operating-system call is treated as optional: a missing registry value, an
older Windows API, or a non-Windows test host must never prevent the editor
from starting.  High Contrast takes precedence over the ordinary application
light/dark preference.
"""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from typing import Any, Literal, Mapping

try:  # ``winreg`` is absent on non-Windows Python builds.
    import winreg as _winreg
except ImportError:  # pragma: no cover - exercised on non-Windows hosts
    _winreg = None


ThemeMode = Literal["light", "dark", "high_contrast"]

_IS_WINDOWS = os.name == "nt"
_PERSONALIZE_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
)
_HIGH_CONTRAST_KEY = r"Control Panel\Accessibility\HighContrast"

SPI_GETHIGHCONTRAST = 0x0042
HCF_HIGHCONTRASTON = 0x00000001
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19

_SYSTEM_COLOR_INDICES = {
    "window": 5,  # COLOR_WINDOW
    "window_text": 8,  # COLOR_WINDOWTEXT
    "highlight": 13,  # COLOR_HIGHLIGHT
    "highlight_text": 14,  # COLOR_HIGHLIGHTTEXT
    "button_face": 15,  # COLOR_BTNFACE
    "border": 16,  # COLOR_BTNSHADOW
    "gray_text": 17,  # COLOR_GRAYTEXT
    "button_text": 18,  # COLOR_BTNTEXT
    "info_text": 23,  # COLOR_INFOTEXT
    "info_background": 24,  # COLOR_INFOBK
}

_FALLBACK_SYSTEM_COLORS = {
    "window": "#FFFFFF",
    "window_text": "#000000",
    "highlight": "#0078D4",
    "highlight_text": "#FFFFFF",
    "button_face": "#F0F0F0",
    "border": "#A0A0A0",
    "gray_text": "#6D6D6D",
    "button_text": "#000000",
    "info_text": "#000000",
    "info_background": "#FFFFE1",
}


@dataclass(frozen=True, slots=True)
class WindowsThemeState:
    """A stable snapshot of the user's Windows application theme."""

    mode: ThemeMode
    apps_use_light_theme: bool
    high_contrast: bool

    @property
    def is_dark(self) -> bool:
        """Return whether the normal Windows application theme is dark.

        High Contrast deliberately returns ``False`` here.  Its title bar and
        colours are owned by Windows and must not be overridden as dark mode.
        """

        return self.mode == "dark"


@dataclass(frozen=True, slots=True)
class ThemePalette:
    """Tk-friendly colours derived from a :class:`WindowsThemeState`."""

    mode: ThemeMode
    background: str
    surface: str
    field_background: str
    foreground: str
    field_foreground: str
    muted_foreground: str
    disabled_foreground: str
    button_background: str
    button_active_background: str
    button_active_foreground: str
    border: str
    selection_background: str
    selection_foreground: str
    warning_foreground: str
    readonly_foreground: str
    draft_background: str
    draft_foreground: str


class _HIGHCONTRASTW(ctypes.Structure):
    _fields_ = (
        ("cbSize", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("lpszDefaultScheme", ctypes.c_wchar_p),
    )


def _read_registry_value(path: str, name: str) -> Any | None:
    if not _IS_WINDOWS or _winreg is None:
        return None
    try:
        with _winreg.OpenKey(_winreg.HKEY_CURRENT_USER, path) as key:
            value, _value_type = _winreg.QueryValueEx(key, name)
            return value
    except Exception:
        return None


def _integer_setting(value: Any) -> int | None:
    """Parse a registry integer without treating arbitrary text as true."""

    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip(), 10)
        except ValueError:
            return None
    return None


def read_apps_use_light_theme() -> bool:
    """Read ``AppsUseLightTheme``, defaulting safely to Windows light mode.

    Windows is allowed to omit this value.  Absence means the normal/default
    light application theme, so it is not an error and must not imply dark.
    """

    parsed = _integer_setting(
        _read_registry_value(_PERSONALIZE_KEY, "AppsUseLightTheme")
    )
    return True if parsed is None else parsed != 0


def _get_user32() -> Any | None:
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.user32
    except Exception:
        return None


def _query_high_contrast_via_spi() -> bool | None:
    user32 = _get_user32()
    if user32 is None:
        return None
    high_contrast = _HIGHCONTRASTW()
    high_contrast.cbSize = ctypes.sizeof(_HIGHCONTRASTW)
    try:
        succeeded = user32.SystemParametersInfoW(
            SPI_GETHIGHCONTRAST,
            high_contrast.cbSize,
            ctypes.byref(high_contrast),
            0,
        )
    except Exception:
        return None
    if not succeeded:
        return None
    return bool(high_contrast.dwFlags & HCF_HIGHCONTRASTON)


def _read_high_contrast_registry_fallback() -> bool:
    parsed = _integer_setting(_read_registry_value(_HIGH_CONTRAST_KEY, "Flags"))
    # Typical values are 126 (off) and 127 (on).  Test the documented low bit;
    # checking whether the text contains "1" would incorrectly classify 126.
    return bool(parsed is not None and parsed & HCF_HIGHCONTRASTON)


def is_high_contrast_enabled() -> bool:
    """Return the Windows High Contrast state without propagating API errors."""

    via_spi = _query_high_contrast_via_spi()
    if via_spi is not None:
        return via_spi
    return _read_high_contrast_registry_fallback()


def detect_windows_theme() -> WindowsThemeState:
    """Capture the current Windows app theme, with High Contrast precedence."""

    apps_use_light_theme = read_apps_use_light_theme()
    high_contrast = is_high_contrast_enabled()
    if high_contrast:
        mode: ThemeMode = "high_contrast"
    else:
        mode = "light" if apps_use_light_theme else "dark"
    return WindowsThemeState(
        mode=mode,
        apps_use_light_theme=apps_use_light_theme,
        high_contrast=high_contrast,
    )


def _colorref_to_hex(colorref: int) -> str:
    """Convert Win32 ``0x00BBGGRR`` COLORREF to Tk ``#RRGGBB``."""

    value = int(colorref) & 0x00FFFFFF
    red = value & 0xFF
    green = (value >> 8) & 0xFF
    blue = (value >> 16) & 0xFF
    return f"#{red:02X}{green:02X}{blue:02X}"


def get_windows_system_colors() -> dict[str, str]:
    """Return Windows semantic system colours as Tk hexadecimal strings."""

    colors = dict(_FALLBACK_SYSTEM_COLORS)
    user32 = _get_user32()
    if user32 is None:
        return colors
    for name, index in _SYSTEM_COLOR_INDICES.items():
        try:
            colors[name] = _colorref_to_hex(user32.GetSysColor(index))
        except Exception:
            # Retain the per-colour fallback rather than failing the whole UI.
            continue
    return colors


def build_palette(
    state: WindowsThemeState,
    *,
    system_colors: Mapping[str, str] | None = None,
) -> ThemePalette:
    """Build an accessible palette for standard ``tkinter``/``ttk`` widgets."""

    colors = dict(_FALLBACK_SYSTEM_COLORS)
    colors.update(
        get_windows_system_colors() if system_colors is None else system_colors
    )

    if state.mode == "high_contrast":
        return ThemePalette(
            mode=state.mode,
            background=colors["button_face"],
            surface=colors["button_face"],
            field_background=colors["window"],
            foreground=colors["button_text"],
            field_foreground=colors["window_text"],
            muted_foreground=colors["window_text"],
            disabled_foreground=colors["gray_text"],
            button_background=colors["button_face"],
            button_active_background=colors["highlight"],
            button_active_foreground=colors["highlight_text"],
            border=colors["border"],
            selection_background=colors["highlight"],
            selection_foreground=colors["highlight_text"],
            warning_foreground=colors["window_text"],
            readonly_foreground=colors["window_text"],
            draft_background=colors["highlight"],
            draft_foreground=colors["highlight_text"],
        )

    if state.mode == "dark":
        return ThemePalette(
            mode=state.mode,
            background="#202020",
            surface="#252525",
            field_background="#1E1E1E",
            foreground="#F5F5F5",
            field_foreground="#F5F5F5",
            muted_foreground="#C7C7C7",
            # Keep disabled controls visibly distinct without making their
            # Japanese text look clipped/faded on the #252525 card surface.
            disabled_foreground="#949494",
            button_background="#333333",
            button_active_background="#404040",
            button_active_foreground="#F5F5F5",
            border="#4A4A4A",
            selection_background=colors["highlight"],
            selection_foreground=colors["highlight_text"],
            warning_foreground="#FFB900",
            readonly_foreground="#C7C7C7",
            draft_background="#4A3D18",
            draft_foreground="#FFF4CE",
        )

    return ThemePalette(
        mode=state.mode,
        background=colors["button_face"],
        surface=colors["button_face"],
        field_background=colors["window"],
        foreground=colors["button_text"],
        field_foreground=colors["window_text"],
        muted_foreground=colors["gray_text"],
        disabled_foreground=colors["gray_text"],
        button_background=colors["button_face"],
        button_active_background=colors["highlight"],
        button_active_foreground=colors["highlight_text"],
        border=colors["border"],
        selection_background=colors["highlight"],
        selection_foreground=colors["highlight_text"],
        warning_foreground="#A4262C",
        readonly_foreground=colors["gray_text"],
        draft_background=colors["info_background"],
        draft_foreground=colors["info_text"],
    )


def _get_dwmapi() -> Any | None:
    if not _IS_WINDOWS:
        return None
    try:
        return ctypes.windll.dwmapi
    except Exception:
        return None


def _window_handle(window_or_hwnd: Any) -> int | None:
    if isinstance(window_or_hwnd, bool):
        return None
    if isinstance(window_or_hwnd, int):
        return window_or_hwnd if window_or_hwnd > 0 else None
    try:
        update = getattr(window_or_hwnd, "update_idletasks", None)
        if callable(update):
            update()
        # A Tk toplevel's ``winfo_id()`` is the inner Tk child HWND.  DWM
        # attributes belong to the native wrapper HWND returned by ``wm
        # frame``.  Prefer that handle so the title bar actually follows the
        # Windows app theme.
        tk_app = getattr(window_or_hwnd, "tk", None)
        window_name = getattr(window_or_hwnd, "_w", None)
        if tk_app is not None and window_name:
            try:
                frame = tk_app.call("wm", "frame", window_name)
                hwnd = int(str(frame), 0)
                if hwnd > 0:
                    return hwnd
            except Exception:
                pass

        child_hwnd = int(window_or_hwnd.winfo_id())
        if child_hwnd <= 0:
            return None
        user32 = _get_user32()
        if user32 is not None:
            try:
                parent = int(user32.GetParent(ctypes.c_void_p(child_hwnd)) or 0)
                if parent > 0:
                    return parent
            except Exception:
                pass
        return child_hwnd
    except Exception:
        return None


def apply_dark_title_bar(window_or_hwnd: Any, dark: bool) -> bool:
    """Best-effort DWM dark-title-bar toggle for a Tk window or raw HWND.

    Attribute 20 is current on supported Windows releases; attribute 19 is
    tried as the older Windows 10 fallback.  ``False`` means unsupported or
    failed and is intentionally non-fatal.
    """

    hwnd = _window_handle(window_or_hwnd)
    dwmapi = _get_dwmapi()
    if hwnd is None or dwmapi is None:
        return False
    enabled = ctypes.c_int(1 if dark else 0)
    for attribute in (
        DWMWA_USE_IMMERSIVE_DARK_MODE,
        DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
    ):
        try:
            result = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                attribute,
                ctypes.byref(enabled),
                ctypes.sizeof(enabled),
            )
        except Exception:
            continue
        if result == 0:  # S_OK
            return True
    return False


def apply_title_bar_theme(window_or_hwnd: Any, state: WindowsThemeState) -> bool:
    """Apply only the ordinary dark-title-bar preference for ``state``."""

    if state.high_contrast or state.mode == "high_contrast":
        # Do not ask DWM for either a light or dark immersive title bar while
        # an accessibility theme owns those colours.
        return False
    return apply_dark_title_bar(window_or_hwnd, state.is_dark)


__all__ = [
    "DWMWA_USE_IMMERSIVE_DARK_MODE",
    "DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1",
    "HCF_HIGHCONTRASTON",
    "SPI_GETHIGHCONTRAST",
    "ThemeMode",
    "ThemePalette",
    "WindowsThemeState",
    "apply_dark_title_bar",
    "apply_title_bar_theme",
    "build_palette",
    "detect_windows_theme",
    "get_windows_system_colors",
    "is_high_contrast_enabled",
    "read_apps_use_light_theme",
]
