from __future__ import annotations

import math
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk

import pytest

from uid_pal_editor.rounded_ui import RoundedCard


@pytest.mark.parametrize("width,height", ((100, 50), (20, 20), (6, 4)))
def test_rounded_points_are_bounded_and_symmetric(width: int, height: int) -> None:
    card = object.__new__(RoundedCard)
    card.radius = 14

    points = card._rounded_points(width, height)

    assert len(points) >= 16
    assert len(points) % 2 == 0
    xs = points[0::2]
    ys = points[1::2]
    assert min(xs) == 1
    assert max(xs) == width - 1
    assert min(ys) == 1
    assert max(ys) == height - 1
    assert all(1 <= x <= width - 1 for x in xs)
    assert all(1 <= y <= height - 1 for y in ys)
    assert sorted(width - x for x in xs) == sorted(xs)
    assert sorted(height - y for y in ys) == sorted(ys)


def test_rounded_points_follow_true_quarter_circles() -> None:
    card = object.__new__(RoundedCard)
    card.radius = 14
    points = card._rounded_points(100, 50)
    pairs = list(zip(points[0::2], points[1::2], strict=True))
    corner_centres = ((85, 15), (85, 35), (15, 35), (15, 15))
    points_per_corner = len(pairs) // 4

    for corner, (center_x, center_y) in enumerate(corner_centres):
        start = corner * points_per_corner
        for x, y in pairs[start : start + points_per_corner]:
            distance = math.hypot(x - center_x, y - center_y)
            # Integer Canvas coordinates introduce at most about half a pixel
            # of radial error for the sampled 14px circle.
            assert abs(distance - card.radius) < 0.6


@pytest.fixture(scope="module")
def tk_root() -> tk.Tk:
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - headless Linux CI
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def test_rounded_card_tk_geometry_and_palette_smoke(tk_root: tk.Tk) -> None:
    card = RoundedCard(
        tk_root,
        title="数値・強化",
        radius=16,
        inset=7,
        padding=8,
        expand=True,
    )
    card.pack(fill="both", expand=True)
    card.body.configure(width=240, height=80)
    tk_root.update_idletasks()

    card._on_canvas_configure(SimpleNamespace(width=320, height=140))

    coordinates = tuple(int(round(value)) for value in card.coords(card._shape))
    assert coordinates == card._rounded_points(320, 140)
    assert int(float(card.itemcget(card._window, "width"))) == 306
    assert int(float(card.itemcget(card._window, "height"))) == 126
    assert card.bbox(card._window) == (7, 7, 313, 133)
    assert card.itemcget(card._shape, "smooth") in {"0", "false"}
    assert card.title_label is not None
    assert card.title_label.cget("text") == "数値・強化"

    card.set_palette(
        background="#101010",
        surface="#202020",
        border="#303030",
    )
    assert card.cget("background") == "#101010"
    assert card.itemcget(card._shape, "fill") == "#202020"
    assert card.itemcget(card._shape, "outline") == "#303030"


def test_expanding_card_never_places_content_beyond_canvas(tk_root: tk.Tk) -> None:
    card = RoundedCard(tk_root, title="狭いカード", inset=7, expand=True)
    for row in range(30):
        ttk.Label(card.body, text=f"項目 {row}").grid(row=row, column=0)
    tk_root.update_idletasks()
    assert card._content.winfo_reqheight() > 180

    card._on_canvas_configure(SimpleNamespace(width=260, height=180))

    assert int(float(card.itemcget(card._window, "width"))) == 246
    assert int(float(card.itemcget(card._window, "height"))) == 166
    assert card.bbox(card._window) == (7, 7, 253, 173)


def test_nonexpanding_card_window_follows_latest_content_request(tk_root: tk.Tk) -> None:
    card = RoundedCard(tk_root, inset=7, expand=False)
    label = ttk.Label(card.body, text="折り返し後は古い高さを保持しない", wraplength=90)
    label.grid(sticky="ew")
    tk_root.update_idletasks()

    card._on_canvas_configure(SimpleNamespace(width=420, height=120))

    assert int(float(card.itemcget(card._window, "width"))) == 406
    assert int(float(card.itemcget(card._window, "height"))) == 0


def test_card_descendants_use_surface_styles(tk_root: tk.Tk) -> None:
    style = ttk.Style(tk_root)
    style.configure("TFrame", background="#101010")
    style.configure("TLabel", background="#101010", foreground="#eeeeee")
    style.configure("Readonly.TLabel", foreground="#999999")
    style.configure("TNotebook", background="#101010")

    card = RoundedCard(tk_root, title="表面")
    plain_frame = ttk.Frame(card.body)
    plain_label = ttk.Label(plain_frame, text="通常")
    readonly_label = ttk.Label(
        plain_frame,
        text="読取専用",
        style="Readonly.TLabel",
    )
    notebook = ttk.Notebook(card.body)
    checkbutton = ttk.Checkbutton(card.body, text="内部・特殊も表示")
    plain_frame.grid()
    plain_label.grid()
    readonly_label.grid()
    notebook.grid()
    checkbutton.grid()

    card.set_palette(
        background="#101010",
        surface="#202020",
        border="#303030",
    )

    assert plain_frame.cget("style") == "RoundedCard.TFrame"
    assert plain_label.cget("style") == "RoundedCard.TLabel"
    assert readonly_label.cget("style") == "RoundedCard.Readonly.TLabel"
    assert notebook.cget("style") == "RoundedCard.TNotebook"
    assert checkbutton.cget("style") == "RoundedCard.TCheckbutton"
    assert style.lookup(plain_label.cget("style"), "background") == "#202020"
    assert style.lookup(readonly_label.cget("style"), "background") == "#202020"
    assert style.lookup(readonly_label.cget("style"), "foreground") == "#999999"
    assert style.lookup(notebook.cget("style"), "background") == "#202020"
    for state in ((), ("active",), ("disabled",), ("selected",)):
        assert (
            style.lookup(checkbutton.cget("style"), "background", state)
            == "#202020"
        )


def test_late_child_and_nested_card_match_surface(tk_root: tk.Tk) -> None:
    outer = RoundedCard(tk_root)
    outer.set_palette(
        background="#111111",
        surface="#222222",
        border="#333333",
    )
    late_label = ttk.Label(outer.body, text="後から追加")
    late_label.grid()
    tk_root.update_idletasks()
    outer.refresh_surface_styles()
    assert late_label.cget("style") == "RoundedCard.TLabel"

    nested = RoundedCard(outer.body)
    nested.set_palette(
        background="#111111",
        surface="#222222",
        border="#333333",
    )
    assert nested.cget("background") == "#222222"

    # A new Windows theme must replace, rather than retain, the old local
    # surface colour on already-restyled labels.
    outer.set_palette(
        background="#eeeeee",
        surface="#fafafa",
        border="#cccccc",
    )
    assert ttk.Style(tk_root).lookup(late_label.cget("style"), "background") == "#fafafa"


def test_top_level_card_does_not_use_panedwindow_sash_colour(tk_root: tk.Tk) -> None:
    style = ttk.Style(tk_root)
    style.configure("TPanedwindow", background="#4a4a4a")
    pane = ttk.Panedwindow(tk_root)
    card = RoundedCard(pane)

    card.set_palette(
        background="#202020",
        surface="#252525",
        border="#4a4a4a",
    )

    assert card.cget("background") == "#202020"
