"""Icon-backed, localized Pal species picker for the Tk editor.

Save files store a stable ``CharacterID`` rather than a translated display
name.  This module deliberately keeps the ID and label separate: filtering
may use Japanese/English names, but accepting a row always returns the exact
catalog ID associated with that row.  A current ID which is not present in
the installed catalog is added as a read-only-looking candidate and retained
verbatim, so merely opening the picker never destroys future-game data.

The dialog is independent from :mod:`uid_pal_editor.gui`.  The main window
can pass its existing :class:`~uid_pal_editor.pal_icons.PalIconProvider` and
Windows palette/theme callback without creating another image cache or a
second theme implementation.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import re
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import Any

from .pal_icons import PalIconProvider


_JAPANESE_NAME_KEYS = (
    "name_ja_JP",
    "name_ja-JP",
    "name_ja",
    "name_jp",
    "japanese_name",
)
_ENGLISH_NAME_KEYS = (
    "name_en_US",
    "name_en-US",
    "name_en_GB",
    "name_en-GB",
    "name_en",
    "name",
)
_JAPANESE_LOCALE_KEYS = ("ja-JP", "ja_JP", "ja", "Japanese")
_ELEMENT_NAMES = {
    "Normal": "無属性",
    "Fire": "炎",
    "Water": "水",
    "Electricity": "雷",
    "Electric": "雷",
    "Leaf": "草",
    "Grass": "草",
    "Dark": "闇",
    "Dragon": "竜",
    "Earth": "地",
    "Ground": "地",
    "Ice": "氷",
}


def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _mapping_text(value: Any, keys: Iterable[str]) -> str:
    if not isinstance(value, Mapping):
        return ""
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return _one_line(candidate)
    return ""


def _catalog_call(catalog: Any, method_name: str, *args: Any) -> Any:
    method = getattr(catalog, method_name, None)
    if not callable(method):
        return None
    try:
        return method(*args)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _localized_name(
    metadata: Mapping[str, Any],
    character_id: str,
    japanese_names: Mapping[str, str],
) -> str:
    override = japanese_names.get(character_id.casefold())
    if isinstance(override, str) and override.strip():
        return _one_line(override)

    direct = _mapping_text(metadata, _JAPANESE_NAME_KEYS)
    if direct:
        return direct
    localized = metadata.get("localized_names")
    return _mapping_text(localized, _JAPANESE_LOCALE_KEYS)


def _english_name(catalog: Any, metadata: Mapping[str, Any], character_id: str) -> str:
    direct = _mapping_text(metadata, _ENGLISH_NAME_KEYS)
    if direct:
        return direct
    return _one_line(_catalog_call(catalog, "character_name", character_id))


def _pal_detail(metadata: Mapping[str, Any]) -> str:
    parts: list[str] = []
    stats = metadata.get("stats")
    if isinstance(stats, Mapping):
        index = stats.get("zukan_index")
        if isinstance(index, (int, float)) and not isinstance(index, bool):
            suffix = "" if float(index).is_integer() else "?"
            parts.append(f"図鑑No. {index:g}{suffix}")

    elements = metadata.get("elements")
    if isinstance(elements, Mapping):
        names = []
        for element_id in elements:
            text = str(element_id)
            localized = _ELEMENT_NAMES.get(text, text)
            if localized and localized not in names:
                names.append(localized)
        if names:
            parts.append("・".join(names))
    return " / ".join(parts)


@dataclass(frozen=True, slots=True)
class PalOption:
    """One row in the species picker.

    ``character_id`` is always the value returned to the editor.  Display
    strings are never parsed to recover an ID.
    """

    character_id: str
    display_name: str
    japanese_name: str = ""
    english_name: str = ""
    detail: str = ""
    known: bool = True
    current: bool = False

    @property
    def secondary_name(self) -> str:
        if self.japanese_name and self.english_name:
            if self.japanese_name.casefold() != self.english_name.casefold():
                return self.english_name
        return ""

    @property
    def search_text(self) -> str:
        return " ".join(
            part
            for part in (
                self.display_name,
                self.japanese_name,
                self.english_name,
                self.character_id,
                self.detail,
            )
            if part
        ).casefold()


def build_pal_options(
    catalog: Any,
    *,
    current_id: str = "",
    japanese_names: Mapping[str, str] | None = None,
) -> tuple[PalOption, ...]:
    """Build deterministic picker rows from a game-data catalog.

    Japanese labels are preferred in this order: the optional explicit map,
    Japanese fields on character metadata, then ``localized_names``.  English
    catalog names and finally ``CharacterID`` are safe fallbacks.

    The explicit map is case-insensitive.  It lets a caller attach a bundled
    or game-extracted Japanese locale without changing the catalog model.
    """

    raw_names = japanese_names or {}
    folded_japanese_names = {
        str(key).casefold(): str(value)
        for key, value in raw_names.items()
        if str(key) and isinstance(value, str) and value.strip()
    }
    all_by_folded: dict[str, str] = {}
    for raw_id in getattr(catalog, "character_ids", ()) or ():
        character_id = str(raw_id).strip()
        if character_id:
            all_by_folded.setdefault(character_id.casefold(), character_id)

    # This audited collection contains only forms that can legitimately be
    # selected for a player-owned Pal.  Absence of the contract fails closed;
    # falling back to ``character_ids`` would reintroduce NPC/boss/internal
    # duplicates.
    selectable_by_folded: dict[str, str] = {}
    for raw_id in getattr(catalog, "selectable_character_ids", ()) or ():
        character_id = str(raw_id).strip()
        if character_id:
            selectable_by_folded.setdefault(character_id.casefold(), character_id)

    wanted = str(current_id or "").strip()
    wanted_folded = wanted.casefold()
    result: list[PalOption] = []
    for canonical_id in selectable_by_folded.values():
        # Merely opening and confirming the current row must not canonicalise
        # casing in an existing save.
        character_id = wanted if wanted and canonical_id.casefold() == wanted_folded else canonical_id
        raw_metadata = _catalog_call(catalog, "character_data", character_id)
        metadata = raw_metadata if isinstance(raw_metadata, Mapping) else {}
        japanese = _localized_name(
            metadata, character_id, folded_japanese_names
        )
        english = _english_name(catalog, metadata, character_id)
        display = japanese or english or character_id
        result.append(
            PalOption(
                character_id=character_id,
                display_name=display,
                japanese_name=japanese,
                english_name=english,
                detail=_pal_detail(metadata),
                known=True,
                current=character_id.casefold() == wanted_folded,
            )
        )

    if wanted and wanted_folded not in selectable_by_folded:
        known = wanted_folded in all_by_folded
        raw_metadata = _catalog_call(catalog, "character_data", wanted)
        metadata = raw_metadata if isinstance(raw_metadata, Mapping) else {}
        japanese = _localized_name(metadata, wanted, folded_japanese_names) if known else ""
        english = _english_name(catalog, metadata, wanted) if known else ""
        display = japanese or english or (
            wanted if known else "不明なパル（現在値を保持）"
        )
        detail = _pal_detail(metadata) if known else "カタログ未収録"
        detail = " / ".join(
            part
            for part in (detail, "現在値のみ保持・新規選択対象外")
            if part
        )
        result.append(
            PalOption(
                character_id=wanted,
                display_name=display,
                japanese_name=japanese,
                english_name=english,
                detail=detail,
                known=known,
                current=True,
            )
        )

    result.sort(
        key=lambda option: (
            not option.current,
            option.display_name.casefold(),
            option.character_id.casefold(),
        )
    )
    return tuple(result)


def filter_pal_options(
    options: Iterable[PalOption], query: str
) -> tuple[PalOption, ...]:
    """Match every whitespace-separated term against names, ID and details."""

    terms = tuple(part.casefold() for part in str(query).split() if part)
    source = tuple(options)
    if not terms:
        return source
    return tuple(
        option
        for option in source
        if all(term in option.search_text for term in terms)
    )


class PalPickerDialog(tk.Toplevel):
    """Modal, icon-backed ``CharacterID`` picker.

    Construct the dialog, then call :meth:`show_modal` if a synchronous return
    value is convenient.  Alternatively, supply ``on_select`` and let the
    normal Tk event loop continue.  The callback runs only after 決定 or a
    double-click; キャンセル never mutates the editor.

    ``theme_applier`` should have the same shape as the main GUI's
    ``_apply_tk_palette(widget, palette)`` helper.  Standard ttk styles are
    inherited even when no callback is supplied.
    """

    def __init__(
        self,
        parent: tk.Misc,
        catalog: Any,
        *,
        current_id: str = "",
        on_select: Callable[[str], None] | None = None,
        icon_provider: PalIconProvider | None = None,
        japanese_names: Mapping[str, str] | None = None,
        palette: Any = None,
        theme_applier: Callable[[tk.Misc, Any], None] | None = None,
        title: str = "パルの種類を変更",
    ) -> None:
        super().__init__(parent)
        self.parent_window = parent.winfo_toplevel()
        self.catalog = catalog
        self.current_id = str(current_id or "")
        self.on_select = on_select
        self.result: str | None = None
        self._palette = palette
        self._theme_applier = theme_applier
        self._all_options = build_pal_options(
            catalog,
            current_id=self.current_id,
            japanese_names=japanese_names,
        )
        self._visible_options: dict[str, PalOption] = {}
        self._row_images: dict[str, tk.PhotoImage] = {}
        self.icon_provider = icon_provider or PalIconProvider(self, catalog)
        self._owns_icon_provider = icon_provider is None
        self.search_var = tk.StringVar(self)
        self.selection_var = tk.StringVar(self, value="パルを選択してください。")
        self.count_var = tk.StringVar(self)

        self.withdraw()
        self.title(title)
        screen_width = max(1, self.winfo_screenwidth())
        screen_height = max(1, self.winfo_screenheight())
        self._preferred_width = min(
            900,
            max(1, screen_width - min(24, screen_width - 1)),
        )
        self._preferred_height = min(
            650,
            max(1, screen_height - min(56, screen_height - 1)),
        )
        self.geometry(f"{self._preferred_width}x{self._preferred_height}")
        self.minsize(
            min(660, self._preferred_width),
            min(440, self._preferred_height),
        )
        self.transient(self.parent_window)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", self.cancel, add="+")
        self.bind("<Return>", self._on_return, add="+")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        self._build_widgets()
        self.apply_palette(palette, theme_applier=theme_applier)
        self._render_rows(select_character_id=self.current_id)
        self._center_on_parent()
        self.deiconify()
        self.update_idletasks()
        self._clamp_to_screen()
        self.after_idle(self._activate_modal)

    def _build_widgets(self) -> None:
        header = ttk.Frame(self, padding=(16, 14, 16, 10))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(
            header,
            text="パルの種類を選択",
            style="Heading.TLabel",
        ).grid(row=0, column=0, sticky="w")
        self.description_label = ttk.Label(
            header,
            text="日本語名・英語名・CharacterIDで検索できます。",
            style="Readonly.TLabel",
            justify=tk.LEFT,
            wraplength=560,
        )
        self.description_label.grid(row=1, column=0, sticky="ew", pady=(3, 9))
        self.description_label.bind(
            "<Configure>",
            lambda event: self._fit_label_wrap(self.description_label, event.width),
            add="+",
        )
        search = ttk.Entry(header, textvariable=self.search_var)
        search.grid(row=2, column=0, sticky="ew")
        search.bind("<KeyRelease>", self._on_search, add="+")
        self.search_entry = search
        ttk.Label(header, textvariable=self.count_var).grid(
            row=2, column=1, sticky="e", padx=(10, 0)
        )

        body = ttk.Frame(self, padding=(16, 0, 16, 0))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        columns = ("name", "english", "detail", "id", "state")
        self.tree = ttk.Treeview(
            body,
            columns=columns,
            show=("tree", "headings"),
            selectmode="browse",
            style="PalPicker.Treeview",
        )
        self.tree.heading("#0", text="アイコン")
        self.tree.heading("name", text="パル名")
        self.tree.heading("english", text="英語名")
        self.tree.heading("detail", text="属性・図鑑")
        self.tree.heading("id", text="CharacterID")
        self.tree.heading("state", text="状態")
        heading_font = tkfont.nametofont("TkHeadingFont", root=self)

        def heading_width(text: str, minimum: int) -> int:
            return max(minimum, heading_font.measure(text) + 26)

        # ttk reserves a native tree indentation before the image.  The old
        # 72--76 px column was narrower than that indent plus the 64 px icon,
        # so the artwork visibly covered the first characters of the Pal name.
        icon_width = heading_width("アイコン", 96)
        name_width = heading_width("パル名", 130)
        english_width = heading_width("英語名", 100)
        detail_width = heading_width("属性・図鑑", 90)
        id_width = heading_width("CharacterID", 140)
        state_width = heading_width("状態", 52)
        self.tree.column(
            "#0", width=icon_width, minwidth=icon_width,
            stretch=False, anchor=tk.CENTER,
        )
        self.tree.column("name", width=max(180, name_width), minwidth=name_width, stretch=True)
        self.tree.column(
            "english", width=max(155, english_width), minwidth=english_width, stretch=True
        )
        self.tree.column(
            "detail", width=max(135, detail_width), minwidth=detail_width, stretch=True
        )
        self.tree.column("id", width=max(220, id_width), minwidth=id_width, stretch=True)
        self.tree.column(
            "state", width=max(52, state_width), minwidth=state_width,
            stretch=False, anchor=tk.CENTER,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.tree.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll = ttk.Scrollbar(body, orient=tk.HORIZONTAL, command=self.tree.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(
            yscrollcommand=y_scroll.set,
            xscrollcommand=x_scroll.set,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select, add="+")
        self.tree.bind("<Double-1>", self._on_double_click, add="+")

        footer = ttk.Frame(self, padding=(16, 10, 16, 14))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.selection_label = ttk.Label(
            footer,
            textvariable=self.selection_var,
            style="Readonly.TLabel",
            justify=tk.LEFT,
            wraplength=520,
        )
        self.selection_label.grid(
            row=0,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=(0, 8),
        )
        self.selection_label.bind(
            "<Configure>",
            lambda event: self._fit_label_wrap(self.selection_label, event.width),
            add="+",
        )
        footer_actions = ttk.Frame(footer)
        footer_actions.grid(row=1, column=0, columnspan=3, sticky="e")
        self.cancel_button = ttk.Button(
            footer_actions,
            text="キャンセル",
            command=self.cancel,
        )
        self.cancel_button.pack(side="left")
        self.accept_button = ttk.Button(footer_actions, text="決定", command=self.accept)
        self.accept_button.pack(side="left", padx=(7, 0))
        self.accept_button.configure(state="disabled")

    @staticmethod
    def _fit_label_wrap(label: ttk.Label, width: int) -> None:
        """Track the allocated width so localized text wraps instead of clipping."""

        width = max(1, int(width))
        wrap = 140 if width <= 1 else max(1, width - 4)
        try:
            current = int(float(label.cget("wraplength")))
        except (TypeError, ValueError, tk.TclError):
            current = 0
        if current != wrap:
            label.configure(wraplength=wrap)

    def apply_palette(
        self,
        palette: Any,
        *,
        theme_applier: Callable[[tk.Misc, Any], None] | None = None,
    ) -> None:
        """Apply a duck-typed Windows ``ThemePalette`` to this dialog.

        This method is safe to call again while the dialog is open when the
        Windows app colour mode changes.
        """

        self._palette = palette
        if theme_applier is not None:
            self._theme_applier = theme_applier
        if palette is None:
            return
        if self._theme_applier is not None:
            self._theme_applier(self, palette)

        background = getattr(palette, "background", None)
        if background:
            self.configure(background=background)
        style = ttk.Style(self)
        style.configure(
            "PalPicker.Treeview",
            rowheight=72,
            background=getattr(palette, "field_background", background),
            fieldbackground=getattr(palette, "field_background", background),
            foreground=getattr(palette, "field_foreground", None),
            bordercolor=getattr(palette, "border", None),
        )
        style.map(
            "PalPicker.Treeview",
            background=[("selected", getattr(palette, "selection_background", ""))],
            foreground=[("selected", getattr(palette, "selection_foreground", ""))],
        )
        if hasattr(self, "tree"):
            current_background = getattr(
                palette, "draft_background", getattr(palette, "surface", "")
            )
            current_foreground = getattr(
                palette, "draft_foreground", getattr(palette, "foreground", "")
            )
            self.tree.tag_configure(
                "current",
                background=current_background,
                foreground=current_foreground,
            )
            self.tree.tag_configure(
                "unknown",
                foreground=getattr(palette, "warning_foreground", current_foreground),
            )

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        try:
            parent_x = self.parent_window.winfo_rootx()
            parent_y = self.parent_window.winfo_rooty()
            parent_width = self.parent_window.winfo_width()
            parent_height = self.parent_window.winfo_height()
        except tk.TclError:
            return
        screen_width = max(1, self.winfo_screenwidth())
        screen_height = max(1, self.winfo_screenheight())
        width = min(
            max(self.winfo_width(), self._preferred_width),
            screen_width,
        )
        height = min(
            max(self.winfo_height(), self._preferred_height),
            screen_height,
        )
        desired_x = parent_x + (parent_width - width) // 2
        desired_y = parent_y + (parent_height - height) // 2
        x = min(max(0, desired_x), max(0, screen_width - width))
        y = min(max(0, desired_y), max(0, screen_height - height))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _clamp_to_screen(self) -> None:
        """Correct for the native window frame after the dialog is mapped.

        Tk's ``geometry`` position describes the outer window while
        ``winfo_rootx/y`` describe the client area.  The difference is only
        known after mapping and grows with Windows DPI.  Correcting the actual
        client rectangle prevents an 8-40 pixel spill beyond the right or
        bottom display edge.
        """

        screen_width = max(1, self.winfo_screenwidth())
        screen_height = max(1, self.winfo_screenheight())
        for _attempt in range(2):
            self.update_idletasks()
            root_x = self.winfo_rootx()
            root_y = self.winfo_rooty()
            width = self.winfo_width()
            height = self.winfo_height()
            shift_x = 0
            shift_y = 0
            if root_x < 0:
                shift_x = -root_x
            elif root_x + width > screen_width:
                shift_x = screen_width - (root_x + width)
            if root_y < 0:
                shift_y = -root_y
            elif root_y + height > screen_height:
                shift_y = screen_height - (root_y + height)
            if not shift_x and not shift_y:
                return
            self.geometry(f"+{self.winfo_x() + shift_x}+{self.winfo_y() + shift_y}")

    def _activate_modal(self) -> None:
        if not self.winfo_exists():
            return
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            # A newly mapped Toplevel can need one additional event-loop turn
            # on some Windows/Tk builds.
            self.after(10, self._activate_modal)
            return
        self.search_entry.focus_set()

    def _selected_option(self) -> PalOption | None:
        selection = self.tree.selection()
        if not selection:
            return None
        return self._visible_options.get(selection[0])

    def _render_rows(self, *, select_character_id: str = "") -> None:
        selected_folded = str(select_character_id or "").casefold()
        visible = filter_pal_options(self._all_options, self.search_var.get())
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._visible_options.clear()
        self._row_images.clear()
        selected_iid: str | None = None
        for index, option in enumerate(visible):
            iid = f"pal-{index}"
            image = self.icon_provider.get(option.character_id, size="list")
            tags = []
            if option.current:
                tags.append("current")
            if not option.known:
                tags.append("unknown")
            row_options: dict[str, Any] = {
                "iid": iid,
                "values": (
                    option.display_name,
                    option.secondary_name,
                    option.detail,
                    option.character_id,
                    "現在" if option.current else "",
                ),
                "tags": tuple(tags),
            }
            # ``PalIconProvider.get`` returns None only if even the bundled
            # unknown fallback cannot be read.  Omitting ``-image`` keeps the
            # dialog usable in that damaged-install case; passing None to Tcl
            # would otherwise be interpreted as an image literally named
            # "None".
            if image is not None:
                row_options["image"] = image
            self.tree.insert("", "end", **row_options)
            self._visible_options[iid] = option
            if image is not None:
                self._row_images[iid] = image
            if option.character_id.casefold() == selected_folded:
                selected_iid = iid

        self.count_var.set(f"{len(visible)} / {len(self._all_options)}体")
        if selected_iid is not None:
            self.tree.selection_set(selected_iid)
            self.tree.focus(selected_iid)
            self.tree.see(selected_iid)
        else:
            self.tree.selection_remove(self.tree.selection())
        self._update_selection_state()

    def _update_selection_state(self) -> None:
        option = self._selected_option()
        if option is None:
            self.selection_var.set("パルを選択してください。")
            self.accept_button.configure(state="disabled")
            return
        suffix = "（カタログ未収録の現在値を保持）" if not option.known else ""
        self.selection_var.set(
            f"選択: {option.display_name}  •  {option.character_id}{suffix}"
        )
        self.accept_button.configure(state="normal")

    def _on_search(self, _event: tk.Event[Any] | None = None) -> None:
        selected = self._selected_option()
        selected_id = selected.character_id if selected else ""
        self._render_rows(select_character_id=selected_id)

    def _on_tree_select(self, _event: tk.Event[Any] | None = None) -> None:
        self._update_selection_state()

    def _on_double_click(self, event: tk.Event[Any]) -> str:
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self.tree.focus(row)
            self.accept()
        return "break"

    def _on_return(self, _event: tk.Event[Any] | None = None) -> str:
        if self.search_entry.focus_get() is self.search_entry:
            # Enter confirms only when a concrete list row is selected.  Raw
            # search text is never interpreted as a CharacterID.
            if self._selected_option() is None:
                return "break"
        self.accept()
        return "break"

    def accept(self) -> None:
        option = self._selected_option()
        if option is None:
            return
        self.result = option.character_id
        if self.on_select is not None:
            self.on_select(option.character_id)
        self._close()

    def cancel(self, _event: tk.Event[Any] | None = None) -> str:
        self.result = None
        self._close()
        return "break"

    def _close(self) -> None:
        try:
            if self.grab_current() is self:
                self.grab_release()
        except tk.TclError:
            pass
        if self._owns_icon_provider:
            self.icon_provider.clear()
        self.destroy()

    def show_modal(self) -> str | None:
        """Wait for 決定/キャンセル and return the chosen CharacterID."""

        if self.winfo_exists():
            self._activate_modal()
            self.wait_window(self)
        return self.result


def choose_pal(
    parent: tk.Misc,
    catalog: Any,
    **kwargs: Any,
) -> str | None:
    """Open :class:`PalPickerDialog` and synchronously return its result."""

    return PalPickerDialog(parent, catalog, **kwargs).show_modal()


__all__ = [
    "PalOption",
    "PalPickerDialog",
    "build_pal_options",
    "choose_pal",
    "filter_pal_options",
]
