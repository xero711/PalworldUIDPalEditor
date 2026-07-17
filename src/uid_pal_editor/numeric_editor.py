"""Bounded numeric editor used by the Tk front end.

The save editor's validation layer remains authoritative.  This widget is a
second, user-facing guardrail: both its text entry and slider are normalised to
an explicit finite range before a value is returned to the caller.

The slider deliberately uses a small, fixed 0..1000 domain.  Mapping that
position with :class:`~decimal.Decimal` avoids asking Tcl/Tk to represent a
signed 64-bit save value exactly as a double.  Text entry therefore retains
exact Int64 values even though a slider can only offer 1001 useful positions.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable


NORMALIZED_SCALE_MIN = Decimal(0)
NORMALIZED_SCALE_MAX = Decimal(1000)


def _finite_decimal(value: Any, *, name: str) -> Decimal:
    """Return *value* as a finite Decimal or raise a helpful ValueError."""

    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, not bool")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
        result = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} cannot be empty")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{name} must be numeric") from exc
    else:
        raise ValueError(f"{name} must be numeric")
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result


def _decimal_places(value: Decimal) -> int:
    return max(0, -value.normalize().as_tuple().exponent)


@dataclass(frozen=True, slots=True)
class NumericBounds:
    """Pure value/range mapping shared by the widget and unit tests."""

    minimum: Decimal
    maximum: Decimal
    integer: bool = True
    resolution: Decimal = Decimal(1)

    @classmethod
    def create(
        cls,
        minimum: Any,
        maximum: Any,
        *,
        integer: bool = True,
        resolution: Any = 1,
    ) -> "NumericBounds":
        low = _finite_decimal(minimum, name="minimum")
        high = _finite_decimal(maximum, name="maximum")
        step = _finite_decimal(resolution, name="resolution")
        if low > high:
            raise ValueError("minimum cannot exceed maximum")
        if step <= 0:
            raise ValueError("resolution must be greater than zero")
        if integer:
            if low != low.to_integral_value():
                raise ValueError("minimum must be an integer")
            if high != high.to_integral_value():
                raise ValueError("maximum must be an integer")
            if step != step.to_integral_value():
                raise ValueError("resolution must be an integer")
        return cls(low, high, bool(integer), step)

    @property
    def decimal_places(self) -> int:
        return 0 if self.integer else _decimal_places(self.resolution)

    def coerce(self, value: Any) -> Decimal:
        """Parse, clamp and snap *value* to this range."""

        parsed = _finite_decimal(value, name="value")
        if self.integer and parsed != parsed.to_integral_value():
            # Text APIs should not silently turn 1.9 into 2 for integer fields.
            raise ValueError("value must be an integer")
        if parsed <= self.minimum:
            return self.minimum
        if parsed >= self.maximum:
            return self.maximum
        steps = ((parsed - self.minimum) / self.resolution).to_integral_value(
            rounding=ROUND_HALF_UP
        )
        snapped = self.minimum + steps * self.resolution
        return min(self.maximum, max(self.minimum, snapped))

    def format(self, value: Any) -> str:
        coerced = self.coerce(value)
        if self.integer:
            return str(int(coerced))
        return f"{coerced:.{self.decimal_places}f}"

    def position_for(self, value: Any) -> float:
        """Map a value to the fixed Tcl-safe 0..1000 slider domain."""

        coerced = self.coerce(value)
        span = self.maximum - self.minimum
        if not span:
            return float(NORMALIZED_SCALE_MIN)
        position = (
            (coerced - self.minimum)
            * NORMALIZED_SCALE_MAX
            / span
        )
        return float(min(NORMALIZED_SCALE_MAX, max(NORMALIZED_SCALE_MIN, position)))

    def value_for_position(self, position: Any) -> Decimal:
        """Map a 0..1000 slider position back to a bounded snapped value."""

        normalized = _finite_decimal(position, name="position")
        normalized = min(
            NORMALIZED_SCALE_MAX,
            max(NORMALIZED_SCALE_MIN, normalized),
        )
        if self.minimum == self.maximum:
            return self.minimum
        raw = self.minimum + (
            (self.maximum - self.minimum)
            * normalized
            / NORMALIZED_SCALE_MAX
        )
        return self.coerce(raw)


def make_numeric_bounds(
    minimum: Any,
    maximum: Any,
    *,
    integer: bool = True,
    resolution: Any = 1,
) -> NumericBounds:
    """Public convenience constructor for a validated bounds specification."""

    return NumericBounds.create(
        minimum,
        maximum,
        integer=integer,
        resolution=resolution,
    )


class BoundedNumericEditor(ttk.Frame):
    """A compact bounded slider plus exact numeric text entry.

    ``set_text``/``get_text`` intentionally mirror the GUI's existing string
    widget API.  An empty string is preserved so an absent/read-only save field
    can remain visibly empty and the existing validation layer can reject a
    user-cleared required value.  Other malformed values (including NaN and
    infinities) safely restore the last valid value, or the minimum when none
    exists.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        minimum: Any,
        maximum: Any,
        integer: bool = True,
        resolution: Any = 1,
        formatter: Callable[[int | Decimal], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._bounds = make_numeric_bounds(
            minimum,
            maximum,
            integer=integer,
            resolution=resolution,
        )
        self._formatter = formatter
        self._enabled = True
        self._syncing = False
        self._empty = False
        self._last_valid: Decimal | None = self._bounds.minimum
        # Last value accepted by the widget, including an intentional blank.
        # This is separate from ``_last_valid`` because the latter is also the
        # fallback used while malformed text is being edited.
        self._current_value: Decimal | None = self._bounds.minimum

        self.columnconfigure(0, weight=1)
        self._scale_var = tk.DoubleVar(self, value=0.0)
        self._text_var = tk.StringVar(self)
        self._range_var = tk.StringVar(self)
        self.scale = ttk.Scale(
            self,
            from_=float(NORMALIZED_SCALE_MIN),
            to=float(NORMALIZED_SCALE_MAX),
            orient=tk.HORIZONTAL,
            variable=self._scale_var,
            command=self._on_scale,
        )
        self.scale.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry = ttk.Entry(
            self,
            textvariable=self._text_var,
            width=18,
            justify=tk.RIGHT,
        )
        self.entry.grid(row=0, column=1, sticky="ew")
        self.range_label = ttk.Label(
            self,
            textvariable=self._range_var,
            style="NumericRange.TLabel",
            anchor=tk.E,
            justify=tk.RIGHT,
            wraplength=240,
        )
        self.range_label.grid(
            row=1,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(1, 0),
        )

        self.entry.bind("<KeyRelease>", self._on_key_release, add="+")
        self.entry.bind("<FocusOut>", self._on_commit, add="+")
        self.entry.bind("<Return>", self._on_commit, add="+")
        self.bind("<Configure>", self._on_resize, add="+")
        self._update_range_label()
        self.set_value(self._bounds.minimum)

    @property
    def bounds(self) -> NumericBounds:
        return self._bounds

    def _canonical_format(self, value: Decimal) -> str:
        canonical = self._bounds.format(value)
        if self._formatter is None:
            return canonical
        typed_value: int | Decimal = int(value) if self._bounds.integer else value
        try:
            formatted = str(self._formatter(typed_value))
            # Existing GUI parsers consume this text; a formatter must not turn
            # it into a non-numeric label such as "100 HP".
            self._bounds.coerce(formatted)
        except (TypeError, ValueError, InvalidOperation):
            return canonical
        return formatted

    def _update_range_label(self) -> None:
        low = self._bounds.format(self._bounds.minimum)
        high = self._bounds.format(self._bounds.maximum)
        self._range_var.set(f"最小 {low}  /  最大 {high}")

    def _on_resize(self, event: tk.Event[Any]) -> None:
        """Wrap long Int64 limits instead of clipping them at high DPI."""

        width = max(1, int(event.width))
        wrap = 120 if width <= 1 else max(1, width - 4)
        try:
            current = int(float(self.range_label.cget("wraplength")))
        except (TypeError, ValueError, tk.TclError):
            current = 0
        if current != wrap:
            self.range_label.configure(wraplength=wrap)

    def _set_decimal(self, value: Decimal, *, notify: bool = False) -> None:
        value = self._bounds.coerce(value)
        text = self._canonical_format(value)
        previous = self._current_value
        self._syncing = True
        try:
            self._last_valid = value
            self._current_value = value
            self._empty = False
            self._text_var.set(text)
            self._scale_var.set(self._bounds.position_for(value))
        finally:
            self._syncing = False
        if notify and previous != value:
            self.event_generate("<<BoundedNumericChanged>>", when="tail")

    def _fallback_value(self) -> Decimal:
        candidate = self._last_valid
        if candidate is None:
            candidate = self._bounds.minimum
        return self._bounds.coerce(candidate)

    def _commit_text(self, *, preserve_empty: bool, notify: bool = False) -> str:
        text = self._text_var.get().strip()
        if not text and preserve_empty:
            previous = self._current_value
            self._empty = True
            self._current_value = None
            if notify and previous is not None:
                self.event_generate("<<BoundedNumericChanged>>", when="tail")
            return ""
        try:
            value = self._bounds.coerce(text)
        except (TypeError, ValueError, InvalidOperation):
            value = self._fallback_value()
        self._set_decimal(value, notify=notify)
        return self._text_var.get()

    def _on_key_release(self, _event: tk.Event[Any] | None = None) -> None:
        if self._syncing or not self._enabled:
            return
        text = self._text_var.get().strip()
        if not text:
            previous = self._current_value
            self._empty = True
            self._current_value = None
            if previous is not None:
                self.event_generate("<<BoundedNumericChanged>>", when="tail")
            return
        try:
            parsed = _finite_decimal(text, name="value")
            if self._bounds.integer and parsed != parsed.to_integral_value():
                return
        except ValueError:
            return
        # Clamp immediately when a complete typed number crosses a boundary;
        # otherwise retain the user's in-progress spelling until commit.
        if parsed < self._bounds.minimum or parsed > self._bounds.maximum:
            self._set_decimal(self._bounds.coerce(parsed), notify=True)
            return
        value = self._bounds.coerce(parsed)
        previous = self._current_value
        self._last_valid = value
        self._current_value = value
        self._empty = False
        self._syncing = True
        try:
            self._scale_var.set(self._bounds.position_for(value))
        finally:
            self._syncing = False
        if previous != value:
            self.event_generate("<<BoundedNumericChanged>>", when="tail")

    def _on_commit(self, _event: tk.Event[Any] | None = None) -> str:
        result = self._commit_text(preserve_empty=True, notify=True)
        return "break" if _event is not None and _event.keysym == "Return" else result

    def _on_scale(self, position: str) -> None:
        if self._syncing or not self._enabled:
            return
        try:
            value = self._bounds.value_for_position(position)
        except ValueError:
            value = self._fallback_value()
        self._set_decimal(value, notify=True)

    def set_value(self, value: Any) -> None:
        """Set a numeric value; ``None`` means an intentionally empty field."""

        if value is None:
            self.set_text("")
            return
        try:
            coerced = self._bounds.coerce(value)
        except (TypeError, ValueError, InvalidOperation):
            coerced = self._fallback_value()
        self._set_decimal(coerced)

    def get_text(self) -> str:
        """Return finite, parseable, bounded text (or an intentional blank)."""

        return self._commit_text(preserve_empty=True)

    def set_text(self, text: Any) -> None:
        """Set text through the same safe normalisation used for typed input."""

        if text is None or not str(text).strip():
            self._syncing = True
            try:
                self._empty = True
                self._last_valid = None
                self._current_value = None
                self._text_var.set("")
                self._scale_var.set(float(NORMALIZED_SCALE_MIN))
            finally:
                self._syncing = False
            return
        try:
            value = self._bounds.coerce(str(text).strip())
        except (TypeError, ValueError, InvalidOperation):
            value = self._fallback_value()
        self._set_decimal(value)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        state = "normal" if self._enabled else "disabled"
        self.scale.configure(state=state)
        self.entry.configure(state=state)

    def is_enabled(self) -> bool:
        return self._enabled

    def configure_bounds(
        self,
        *,
        minimum: Any | None = None,
        maximum: Any | None = None,
        integer: bool | None = None,
        resolution: Any | None = None,
    ) -> None:
        """Replace bounds and safely reclamp the current value."""

        old = self._bounds
        current_text = self._text_var.get()
        was_empty = not current_text.strip()
        self._bounds = make_numeric_bounds(
            old.minimum if minimum is None else minimum,
            old.maximum if maximum is None else maximum,
            integer=old.integer if integer is None else integer,
            resolution=old.resolution if resolution is None else resolution,
        )
        self._update_range_label()
        if was_empty:
            self.set_text("")
            return
        try:
            value = self._bounds.coerce(current_text)
        except ValueError:
            value = self._bounds.minimum
        self._last_valid = value
        self._set_decimal(value)


__all__ = [
    "BoundedNumericEditor",
    "NORMALIZED_SCALE_MAX",
    "NORMALIZED_SCALE_MIN",
    "NumericBounds",
    "make_numeric_bounds",
]
