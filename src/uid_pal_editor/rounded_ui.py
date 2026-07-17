"""Small theme-aware rounded containers for the Tk desktop UI.

``ttk`` does not expose a portable rounded ``LabelFrame`` element.  This
module draws only the card outline on a Canvas and keeps ordinary ttk widgets
inside it, so keyboard navigation, Windows scaling and native controls keep
working normally.
"""

from __future__ import annotations

from collections.abc import Iterator
import math
import tkinter as tk
from tkinter import ttk
from typing import Any


class RoundedCard(tk.Canvas):
    """A rounded, themeable card with a public ``body`` ttk frame.

    The card can either follow its contents (toolbars/source panels) or fill
    the geometry allocated by its parent (the two main editor panes).
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str | None = None,
        radius: int = 14,
        inset: int = 7,
        padding: int | tuple[int, ...] = 8,
        expand: bool = False,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("borderwidth", 0)
        kwargs.setdefault("takefocus", False)
        kwargs.setdefault("width", 120)
        kwargs.setdefault("height", 48)
        super().__init__(master, **kwargs)
        self.radius = max(4, int(radius))
        self.inset = max(3, int(inset))
        self.expand = bool(expand)
        self._outer_background = "#F0F0F0"
        self._surface = "#FFFFFF"
        self._border = "#D0D0D0"
        self._surface_style_after_id: str | None = None

        self._shape = self.create_polygon(
            0,
            0,
            1,
            0,
            1,
            1,
            0,
            1,
            # Explicit circular arc samples are used instead of Canvas'
            # ``smooth`` spline.  A smooth polygon interprets the sparse
            # control points as a Bézier-like curve and visibly flattens the
            # four corners at some sizes and DPI scales.
            smooth=False,
            fill=self._surface,
            outline=self._border,
            width=1,
        )
        self._content = ttk.Frame(self, style="RoundedCard.TFrame")
        self._content.columnconfigure(0, weight=1)
        self._content.rowconfigure(1 if title else 0, weight=1 if expand else 0)
        row = 0
        if title:
            self.title_label = ttk.Label(
                self._content,
                text=title,
                style="RoundedCardTitle.TLabel",
            )
            self.title_label.grid(row=0, column=0, sticky="w", padx=padding, pady=(padding, 2))
            row = 1
        else:
            self.title_label = None
        self.body = ttk.Frame(
            self._content,
            style="RoundedCard.TFrame",
            padding=padding,
        )
        self.body.grid(row=row, column=0, sticky="nsew")
        self._window = self.create_window(
            self.inset,
            self.inset,
            anchor="nw",
            window=self._content,
        )
        self.bind("<Configure>", self._on_canvas_configure, add="+")
        self._content.bind("<Configure>", self._on_content_configure, add="+")

    def _rounded_points(self, width: int, height: int) -> tuple[int, ...]:
        left = top = 1
        right = max(left, width - 1)
        bottom = max(top, height - 1)
        radius = min(
            self.radius,
            max(1, (right - left) // 2),
            max(1, (bottom - top) // 2),
        )
        steps = max(4, min(12, radius))
        top_right = (right - radius, top + radius)
        bottom_right = (right - radius, bottom - radius)
        bottom_left = (left + radius, bottom - radius)
        top_left = (left + radius, top + radius)
        pairs: list[tuple[int, int]] = []
        for index in range(steps + 1):
            angle = math.pi * index / (2 * steps)
            dx = round(radius * math.cos(angle))
            dy = round(radius * math.sin(angle))
            # Construct all four quadrants from the same two integer offsets.
            # This avoids one-pixel asymmetry from independently rounding
            # negative trigonometric results at opposite corners.
            pairs.extend(
                (
                    (top_right[0] + dy, top_right[1] - dx),
                    (bottom_right[0] + dx, bottom_right[1] + dy),
                    (bottom_left[0] - dy, bottom_left[1] + dx),
                    (top_left[0] - dx, top_left[1] - dy),
                )
            )
        # The loop above groups equal-angle points for exact symmetry.  Reorder
        # them into clockwise corner arcs before handing them to Canvas.
        pairs = [
            pairs[index * 4 + corner]
            for corner in range(4)
            for index in range(steps + 1)
        ]
        pairs = [
            (min(right, max(left, x)), min(bottom, max(top, y)))
            for x, y in pairs
        ]
        return tuple(coordinate for pair in pairs for coordinate in pair)

    def _on_canvas_configure(self, event: tk.Event[Any]) -> None:
        width = max(2, int(event.width))
        height = max(2, int(event.height))
        self.coords(self._shape, *self._rounded_points(width, height))
        inner_width = max(1, width - self.inset * 2)
        inner_height = max(1, height - self.inset * 2)
        self.itemconfigure(
            self._window,
            width=inner_width,
            # An expanding card must honour the space allocated by its parent.
            # Giving the embedded window its requested height when that height
            # is larger than the Canvas places its lower widgets outside the
            # clipping rectangle.  This was especially visible at 720p and at
            # 150%/200% Windows scaling: horizontal scrollbars and the last
            # form rows appeared to be missing.  The grids inside an expanding
            # card already carry the appropriate weights and therefore shrink
            # or expose their own scrollbars correctly when constrained.
            # A zero Canvas-window height means "follow the embedded widget's
            # requested height".  Keeping an old explicit request here made a
            # non-expanding source/hero card stay hundreds of pixels tall
            # after a wrapped label became shorter at its final width.
            height=inner_height if self.expand else 0,
        )

    def _on_content_configure(self, _event: tk.Event[Any]) -> None:
        self._schedule_surface_styles()
        if not self.expand:
            requested = self._content.winfo_reqheight() + self.inset * 2
            if requested > 1 and int(float(self.cget("height"))) != requested:
                self.configure(height=requested)

    def _schedule_surface_styles(self) -> None:
        """Restyle descendants after a child has been added to the card.

        Tk does not provide a child-added event.  A newly managed child does,
        however, change the requested geometry of ``_content``.  Coalescing
        that notification with ``after_idle`` keeps late-created controls on
        the card surface without creating configure-event recursion.
        """

        if self._surface_style_after_id is not None:
            return
        try:
            self._surface_style_after_id = self.after_idle(
                self._run_scheduled_surface_refresh
            )
        except tk.TclError:
            # The application may close while an idle theme update is pending.
            self._surface_style_after_id = None

    def _run_scheduled_surface_refresh(self) -> None:
        self._surface_style_after_id = None
        self.refresh_surface_styles()

    def refresh_surface_styles(self) -> None:
        """Keep rectangular ttk descendants visually on the card surface.

        ``ttk`` widgets are opaque; they cannot show a Canvas through their
        background.  Default ``TFrame``/``TLabel``/``TNotebook`` styles use the
        application background, which otherwise produces rectangular patches
        that look like broken transparency inside a rounded card.  Local style
        names inherit every existing font/foreground/state map and override
        only the surface background.
        """

        if self._surface_style_after_id is not None:
            try:
                self.after_cancel(self._surface_style_after_id)
            except tk.TclError:
                pass
            self._surface_style_after_id = None
        try:
            style = ttk.Style(self)
            style.configure("RoundedCard.TFrame", background=self._surface)
            style.configure("RoundedCard.TLabel", background=self._surface)
            style.configure("RoundedCard.TNotebook", background=self._surface)
            style.configure("RoundedCard.TCheckbutton", background=self._surface)
            style.map(
                "RoundedCard.TCheckbutton",
                background=[
                    ("disabled", self._surface),
                    ("active", self._surface),
                    ("!disabled", self._surface),
                ],
            )
            descendants = list(self._walk_descendants(self._content))
        except tk.TclError:
            return

        for widget in descendants:
            try:
                current = str(widget.cget("style") or "")
                if isinstance(widget, ttk.Frame):
                    if current in {"", "TFrame"}:
                        widget.configure(style="RoundedCard.TFrame")
                elif isinstance(widget, ttk.Label):
                    if current.startswith("RoundedCard"):
                        style.configure(current, background=self._surface)
                        continue
                    base_style = current or "TLabel"
                    local_style = f"RoundedCard.{base_style}"
                    style.configure(local_style, background=self._surface)
                    widget.configure(style=local_style)
                elif isinstance(widget, ttk.Notebook):
                    if current in {"", "TNotebook"}:
                        widget.configure(style="RoundedCard.TNotebook")
                elif isinstance(widget, ttk.Checkbutton):
                    if current in {"", "TCheckbutton"}:
                        widget.configure(style="RoundedCard.TCheckbutton")
                    elif current.startswith("RoundedCard"):
                        style.configure(current, background=self._surface)
            except tk.TclError:
                # A modal or a card can be destroyed during a theme refresh.
                continue

    @staticmethod
    def _walk_descendants(widget: tk.Misc) -> Iterator[tk.Misc]:
        """Yield every Tk descendant without depending on private widget APIs."""

        for child in widget.winfo_children():
            yield child
            yield from RoundedCard._walk_descendants(child)

    def _resolved_outer_background(self, fallback: str) -> str:
        """Return the colour directly behind this Canvas.

        A card nested inside another card (the pal hero panel) has the surface
        colour behind its rounded corners, while top-level cards have the app
        background.  Using one global colour for both cases leaves a visible
        rectangular halo around the nested card.
        """

        parent: tk.Misc | None = self.master
        while parent is not None:
            if isinstance(parent, RoundedCard):
                return parent._surface
            if isinstance(parent, (tk.Tk, tk.Toplevel)):
                break
            parent = getattr(parent, "master", None)
        return fallback

    def set_palette(self, *, background: str, surface: str, border: str) -> None:
        """Recolour the card after the Windows app theme changes."""

        self._outer_background = self._resolved_outer_background(background)
        self._surface = surface
        self._border = border
        self.configure(background=self._outer_background)
        self.itemconfigure(self._shape, fill=surface, outline=border)
        self.refresh_surface_styles()


__all__ = ["RoundedCard"]
