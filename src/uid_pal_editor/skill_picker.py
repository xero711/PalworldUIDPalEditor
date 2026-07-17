"""Catalog-backed, multi-value skill picker for the Tk editor.

The save stores asset identifiers, while people should be able to choose a
skill by its displayed name and useful metadata.  This module keeps those two
concerns separate: labels are presentation only and a selected combobox item
is always resolved through an internal label-to-ID mapping.  Text typed into
the combobox is therefore a search query, never a value written to a save.

The widget is intentionally independent from :mod:`uid_pal_editor.gui` so its
selection and catalog behaviour can be tested before the larger form adopts
it.  Existing hidden or unknown values supplied through :meth:`set_ids` are
never filtered out or normalised; they remain visible and are returned exactly
as supplied until the user explicitly removes them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any


SKILL_FIELDS = frozenset(
    {"passive_skills", "active_skills", "mastered_skills"}
)
_ACTIVE_FIELDS = frozenset({"active_skills", "mastered_skills"})
_HARD_LIMITS: Mapping[str, int | None] = {
    "passive_skills": 4,
    "active_skills": 3,
    "mastered_skills": None,
}
_ELEMENT_LABELS = {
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

_TREE_STYLE = "SkillPicker.Treeview"
_TREE_COLUMN_LIMITS: Mapping[str, tuple[int, int]] = {
    "name": (100, 1600),
    "detail": (120, 1600),
    "id": (120, 2400),
}
_TREE_COLUMN_HEADINGS = {
    "name": "表示名",
    "detail": "補足",
    "id": "ID",
}


def short_skill_id(value: str) -> str:
    """Return the asset portion of either a short or Unreal enum ID."""

    return value.rsplit("::", 1)[-1]


def skill_identity(field: str, value: str) -> str:
    """Return the case-insensitive identity used only for duplicate checks."""

    _validate_field(field)
    return short_skill_id(value).casefold()


def save_skill_id(field: str, asset_id: str) -> str:
    """Return the save representation for a catalog asset identifier."""

    _validate_field(field)
    short = short_skill_id(str(asset_id))
    if field in _ACTIVE_FIELDS:
        return f"EPalWazaID::{short}"
    return short


def _validate_field(field: str) -> None:
    if field not in SKILL_FIELDS:
        raise ValueError(f"未対応のスキル項目です: {field}")


def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _metadata_text(metadata: Mapping[str, Any], key: str) -> str:
    """Prefer future Japanese catalog fields without inventing translations."""

    for candidate in (
        f"{key}_ja_JP",
        f"{key}_ja",
        f"{key}_jp",
        key,
    ):
        value = metadata.get(candidate)
        if isinstance(value, str) and value.strip():
            return _one_line(value)
    return ""


def _catalog_method(catalog: Any, name: str, *args: Any) -> Any:
    method = getattr(catalog, name, None)
    if not callable(method):
        return None
    try:
        return method(*args)
    except (KeyError, TypeError, ValueError):
        return None


def _folded_ids(values: Iterable[Any]) -> frozenset[str]:
    return frozenset(str(value).casefold() for value in values if str(value))


def _learned_levels(catalog: Any, character_id: str) -> dict[str, int | None]:
    levels: dict[str, int | None] = {}
    if not character_id:
        return levels
    entries = _catalog_method(catalog, "learnset", character_id)
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        return levels
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        raw_id = entry.get("WazaID")
        if not isinstance(raw_id, str) or not raw_id:
            continue
        level = entry.get("level")
        levels[short_skill_id(raw_id).casefold()] = (
            level if isinstance(level, int) and not isinstance(level, bool) else None
        )
    return levels


@dataclass(frozen=True, slots=True)
class SkillOption:
    """One catalog or existing-save skill, with presentation-only metadata."""

    save_id: str
    asset_id: str
    name: str
    detail: str = ""
    description: str = ""
    known: bool = True
    displayable: bool = True
    label: str = ""

    @property
    def search_text(self) -> str:
        return " ".join(
            part
            for part in (
                self.name,
                self.asset_id,
                self.save_id,
                self.detail,
                self.description,
            )
            if part
        ).casefold()


def _passive_detail(catalog: Any, asset_id: str, metadata: Mapping[str, Any]) -> str:
    parts: list[str] = []
    rank = metadata.get("rank")
    if isinstance(rank, (int, float)) and not isinstance(rank, bool):
        parts.append(f"ランク {rank:g}")
    if _catalog_method(catalog, "is_world_tree_passive", asset_id) is True:
        parts.append("世界樹")
    if _catalog_method(catalog, "is_mutation_passive", asset_id) is True:
        parts.append("突然変異")
    description = _metadata_text(metadata, "description")
    if description:
        parts.append(description)
    return " / ".join(parts)


def _active_detail(
    asset_id: str,
    metadata: Mapping[str, Any],
    learned_levels: Mapping[str, int | None],
    mastered: frozenset[str],
) -> str:
    parts: list[str] = []
    element = metadata.get("element")
    if isinstance(element, str) and element:
        parts.append(_ELEMENT_LABELS.get(element, element))
    power = metadata.get("display_power", metadata.get("power"))
    if isinstance(power, (int, float)) and not isinstance(power, bool):
        parts.append(f"威力 {power:g}")
    cooldown = metadata.get("cooldown")
    if isinstance(cooldown, (int, float)) and not isinstance(cooldown, bool):
        parts.append(f"CT {cooldown:g}秒")
    folded = asset_id.casefold()
    if folded in mastered:
        parts.append("習得済み")
    if folded in learned_levels:
        level = learned_levels[folded]
        parts.append(f"Lv{level}習得" if level is not None else "レベル習得")
    return " / ".join(parts)


def option_for_skill_id(
    catalog: Any,
    field: str,
    value: str,
    *,
    character_id: str = "",
    mastered_ids: Iterable[str] = (),
) -> SkillOption:
    """Build a display record for a catalog ID or an existing unknown ID.

    ``value`` is retained verbatim in ``save_id``.  This matters for future
    IDs loaded from a newer game build: merely viewing them must not rewrite
    their enum namespace, spelling, or case.
    """

    _validate_field(field)
    if not isinstance(value, str):
        raise TypeError("スキルIDは文字列である必要があります")
    asset_id = short_skill_id(value)
    if field == "passive_skills":
        known = _catalog_method(catalog, "is_known_passive", value) is True
        metadata = _catalog_method(catalog, "passive_data", value)
        fallback_name = _catalog_method(catalog, "passive_name", value)
        displayable_ids = _folded_ids(
            getattr(catalog, "displayable_passive_ids", ()) or ()
        )
        displayable = asset_id.casefold() in displayable_ids
        detail = ""
    else:
        known = _catalog_method(catalog, "is_known_active", value) is True
        metadata = _catalog_method(catalog, "active_data", value)
        fallback_name = _catalog_method(catalog, "active_name", value)
        displayable = True
        detail = ""

    metadata = metadata if isinstance(metadata, Mapping) else {}
    if known:
        name = _metadata_text(metadata, "name") or _one_line(fallback_name) or asset_id
        description = _metadata_text(metadata, "description")
        if field == "passive_skills":
            detail = _passive_detail(catalog, asset_id, metadata)
            if not displayable:
                detail = " / ".join(part for part in ("内部・特殊", detail) if part)
        else:
            mastered = frozenset(
                short_skill_id(str(item)).casefold() for item in mastered_ids
            )
            detail = _active_detail(
                asset_id,
                metadata,
                _learned_levels(catalog, character_id),
                mastered,
            )
    else:
        name = "不明なスキル（保持）"
        description = ""
        detail = "カタログ未収録・既存IDをそのまま保持"
        displayable = False

    return SkillOption(
        save_id=value,
        asset_id=asset_id,
        name=name,
        detail=detail,
        description=description,
        known=known,
        displayable=displayable,
    )


def make_unique_option_labels(options: Iterable[SkillOption]) -> tuple[SkillOption, ...]:
    """Return options with deterministic, case-insensitively unique labels."""

    source = tuple(options)
    base_labels = tuple(
        (option.name or option.asset_id or option.save_id).strip()
        for option in source
    )
    counts = Counter(label.casefold() for label in base_labels)
    used: set[str] = set()
    result: list[SkillOption] = []
    for option, base in zip(source, base_labels, strict=True):
        label = base
        if counts[base.casefold()] > 1 or label.casefold() in used:
            label = f"{base} [{option.asset_id}]"
        candidate = label
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{label} ({suffix})"
            suffix += 1
        used.add(candidate.casefold())
        result.append(replace(option, label=candidate))
    return tuple(result)


def build_skill_options(
    catalog: Any,
    field: str,
    *,
    include_internal: bool = False,
    character_id: str = "",
    mastered_ids: Iterable[str] = (),
) -> tuple[SkillOption, ...]:
    """Build only the audited candidates usable by ``character_id``.

    ``include_internal`` remains as a source-compatible argument for older
    callers, but deliberately has no effect.  Hidden/internal values and
    techniques outside the selected species' proven compatibility set may be
    preserved as existing values; they must never become new picker choices.
    Missing catalog methods and unknown CharacterIDs fail closed.
    """

    _validate_field(field)
    del include_internal
    if field == "passive_skills":
        if str(character_id).strip():
            raw_ids = _catalog_method(
                catalog, "passive_skill_ids_for_character", character_id
            )
        else:
            # Backwards-compatible catalog browsing has no selected Pal yet.
            # It may show the audited public passive roster, while any actual
            # Pal edit still supplies CharacterID and uses the Pal-only gate.
            raw_ids = getattr(catalog, "selectable_passive_skill_ids", ())
    else:
        raw_ids = _catalog_method(
            catalog, "active_skill_ids_for_character", character_id
        )
    if not isinstance(raw_ids, Iterable) or isinstance(raw_ids, (str, bytes)):
        raw_ids = ()

    options = []
    for asset_id in sorted(
        {str(item) for item in raw_ids if str(item)}, key=str.casefold
    ):
        option = option_for_skill_id(
            catalog,
            field,
            save_skill_id(field, asset_id),
            character_id=character_id,
            mastered_ids=mastered_ids,
        )
        if option.known:
            options.append(option)
    options.sort(key=lambda item: (item.name.casefold(), item.asset_id.casefold()))
    return make_unique_option_labels(options)


def filter_skill_options(
    options: Iterable[SkillOption], query: str
) -> tuple[SkillOption, ...]:
    """Filter options by all whitespace-separated display/metadata terms."""

    terms = tuple(part.casefold() for part in str(query).split() if part)
    if not terms:
        return tuple(options)
    return tuple(
        option
        for option in options
        if all(term in option.search_text for term in terms)
    )


class SkillMultiPicker(ttk.Frame):
    """A catalog-only multi-select editor backed by stable skill IDs."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        field: str,
        max_items: int | None,
    ) -> None:
        _validate_field(field)
        hard_limit = _HARD_LIMITS[field]
        if max_items is not None and (
            isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1
        ):
            raise ValueError("max_itemsは正の整数またはNoneで指定してください")
        if hard_limit is not None and max_items is not None and max_items > hard_limit:
            raise ValueError(
                f"{field}の安全な上限は{hard_limit}件です"
            )

        super().__init__(parent, padding=(0, 2))
        self.field = field
        self.max_items = hard_limit if max_items is None and hard_limit is not None else max_items
        self._catalog: Any = None
        self._character_id = ""
        self._mastered_ids: tuple[str, ...] = ()
        self._ids: list[str] = []
        # ``tkinter.Misc`` already owns a private ``_options`` formatter used
        # by geometry managers, so keep the catalog candidates under a name
        # that cannot shadow Tk internals.
        self._skill_options: tuple[SkillOption, ...] = ()
        self._label_map: dict[str, SkillOption] = {}
        self._visible_options: tuple[SkillOption, ...] = ()
        self._tree_indexes: dict[str, int] = {}
        self._enabled = True
        self._status_message: str | None = None
        self._status_index: int | None = None

        self.choice_var = tk.StringVar(self)
        # Retained only for source compatibility with older integrations.
        # Programmatically setting it can no longer expose unsafe candidates.
        self.internal_var = tk.BooleanVar(self, value=False)
        self.message_var = tk.StringVar(self)
        self.count_var = tk.StringVar(self)

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._tree_style = ttk.Style(self)
        tree_font = tkfont.nametofont("TkDefaultFont", root=self)
        row_padding = max(8, int(round(tree_font.metrics("linespace") * 0.4)))
        self._tree_style.configure(
            _TREE_STYLE,
            rowheight=max(24, tree_font.metrics("linespace") + row_padding),
        )
        self.tree = ttk.Treeview(
            self,
            columns=("name", "detail", "id"),
            show="headings",
            selectmode="browse",
            height=6,
            style=_TREE_STYLE,
        )
        # The enclosing detail tab also scrolls.  Mark this Treeview so the
        # app-level wheel router does not steal wheel events from its own list.
        self.tree._uid_editor_own_scroll = True  # type: ignore[attr-defined]
        for column, heading in _TREE_COLUMN_HEADINGS.items():
            minimum, _maximum = _TREE_COLUMN_LIMITS[column]
            self.tree.heading(column, text=heading)
            self.tree.column(
                column,
                width=minimum,
                minwidth=minimum,
                stretch=False,
            )
        self.tree.grid(row=0, column=0, columnspan=4, sticky="nsew")
        scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        scrollbar.grid(row=0, column=4, sticky="ns")
        horizontal = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.tree.xview)
        horizontal.grid(row=1, column=0, columnspan=4, sticky="ew")
        self.tree.configure(
            yscrollcommand=scrollbar.set,
            xscrollcommand=horizontal.set,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_selection)
        self.tree.bind("<Delete>", self._on_delete_key)

        ttk.Label(self, text="候補を検索・選択").grid(
            row=2, column=0, sticky="w", pady=(6, 2)
        )
        self.combo = ttk.Combobox(
            self,
            textvariable=self.choice_var,
            state="normal",
            postcommand=self._refresh_combo_values,
        )
        self.combo.grid(row=3, column=0, columnspan=3, sticky="ew", padx=(0, 5))
        self.combo.bind("<KeyRelease>", self._on_combo_key)
        self.combo.bind("<<ComboboxSelected>>", self._on_combo_selected)
        self.combo.bind("<Return>", self._on_return_key)
        self.add_button = ttk.Button(self, text="追加", command=self._on_add)
        self.add_button.grid(row=3, column=3, sticky="e")

        controls = ttk.Frame(self)
        controls.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.remove_button = ttk.Button(controls, text="削除", command=self._on_remove)
        self.remove_button.pack(side="left")
        self.up_button = ttk.Button(controls, text="上へ", command=self._on_up)
        self.up_button.pack(side="left", padx=(5, 0))
        self.down_button = ttk.Button(controls, text="下へ", command=self._on_down)
        self.down_button.pack(side="left", padx=(5, 0))
        self.count_label = ttk.Label(self, textvariable=self.count_var)
        self.count_label.grid(
            row=5,
            column=0,
            columnspan=4,
            sticky="e",
            pady=(3, 0),
        )

        self.internal_check = ttk.Checkbutton(
            self,
            text="内部・特殊IDは既存値のみ保持",
            variable=self.internal_var,
            command=self._on_internal_changed,
            state="disabled",
        )
        if field == "passive_skills":
            self.internal_notice = ttk.Label(
                self,
                text="内部・特殊IDは既存値のみ保持し、新規候補には表示しません。",
                style="Readonly.TLabel",
            )
            self.internal_notice.grid(
                row=6, column=0, columnspan=4, sticky="w", pady=(5, 0)
            )
            message_row = 7
        else:
            message_row = 6
        self.message_label = ttk.Label(
            self,
            textvariable=self.message_var,
            style="Readonly.TLabel",
            wraplength=520,
            justify=tk.LEFT,
        )
        self.message_label.grid(
            row=message_row,
            column=0,
            columnspan=4,
            sticky="ew",
            pady=(3, 0),
        )
        self.message_label.bind(
            "<Configure>", self._resize_message_label, add="+"
        )

        self._render_selected()
        self._update_states()

    def _resize_message_label(self, event: tk.Event[Any]) -> None:
        width = max(1, int(event.width))
        wrap = 140 if width <= 1 else max(1, width - 4)
        try:
            current = int(float(self.message_label.cget("wraplength")))
        except (TypeError, ValueError, tk.TclError):
            current = 0
        if current != wrap:
            self.message_label.configure(wraplength=wrap)

    def _clear_status(self) -> None:
        self._status_message = None
        self._status_index = None

    def _fit_tree_columns(self) -> None:
        """Size displayed columns from their current text and keep them scrollable."""

        body_font = tkfont.nametofont("TkDefaultFont", root=self)
        heading_font = tkfont.nametofont("TkHeadingFont", root=self)
        rows = tuple(
            tuple(str(value) for value in self.tree.item(item, "values"))
            for item in self.tree.get_children()
        )
        columns = tuple(_TREE_COLUMN_HEADINGS)
        for position, column in enumerate(columns):
            minimum, maximum = _TREE_COLUMN_LIMITS[column]
            measured = heading_font.measure(_TREE_COLUMN_HEADINGS[column]) + 24
            for row in rows:
                if position < len(row):
                    measured = max(measured, body_font.measure(row[position]) + 24)
            self.tree.column(
                column,
                width=max(minimum, min(maximum, measured)),
                minwidth=minimum,
                stretch=False,
            )

    def set_catalog(
        self,
        catalog: Any,
        character_id: str = "",
        mastered_ids: Iterable[str] = (),
    ) -> None:
        """Replace candidate metadata without changing the selected IDs."""

        self._clear_status()
        self._catalog = catalog
        self._character_id = str(character_id or "")
        self._mastered_ids = tuple(str(item) for item in mastered_ids)
        self._rebuild_options()
        self._render_selected()

    def set_ids(self, values: Iterable[str]) -> None:
        """Show exact save IDs, including duplicates, hidden IDs, and unknowns."""

        selected = list(values)
        if any(not isinstance(item, str) for item in selected):
            raise TypeError("スキルIDはすべて文字列である必要があります")
        self._clear_status()
        self._ids = selected
        self.message_var.set("")
        self._render_selected()
        self._refresh_combo_values()

    def get_ids(self) -> list[str]:
        """Return a defensive copy in the exact current order."""

        return list(self._ids)

    def set_enabled(self, enabled: bool) -> None:
        self._clear_status()
        self._enabled = bool(enabled)
        self._update_states()
        self._refresh_guidance()

    def is_enabled(self) -> bool:
        """Return whether user mutation controls are currently enabled."""

        return self._enabled

    def _rebuild_options(self) -> None:
        if self._catalog is None:
            self._skill_options = ()
        else:
            self._skill_options = build_skill_options(
                self._catalog,
                self.field,
                character_id=self._character_id,
                mastered_ids=self._mastered_ids,
            )
        self._refresh_combo_values()

    def _selected_identity_set(self) -> set[str]:
        return {skill_identity(self.field, item) for item in self._ids}

    def _candidate_identity_set(self) -> set[str]:
        return {
            skill_identity(self.field, option.save_id)
            for option in self._skill_options
        }

    def _is_candidate_option(self, option: SkillOption) -> bool:
        return (
            skill_identity(self.field, option.save_id)
            in self._candidate_identity_set()
        )

    def _refresh_combo_values(self) -> None:
        query = self.choice_var.get().strip()
        selected = self._selected_identity_set()
        candidates = tuple(
            option
            for option in self._skill_options
            if skill_identity(self.field, option.save_id) not in selected
        )
        # Keep the authoritative map independent from the filtered dropdown.
        # In particular, a duplicate-name label contains ``[asset_id]`` for
        # uniqueness and is still a valid exact selection even if that full
        # presentation label is not a literal substring of ``search_text``.
        self._label_map = {option.label: option for option in candidates}
        exact = self._label_map.get(query)
        visible = (exact,) if exact is not None else filter_skill_options(candidates, query)
        self._visible_options = visible
        self.combo.configure(values=tuple(option.label for option in visible))
        self._update_states()
        self._refresh_guidance()

    def _resolved_choice(self) -> SkillOption | None:
        """Resolve only an unambiguous catalog candidate.

        The entry remains a search box: arbitrary text is never serialized.
        An exact presentation label, an exact catalog/save ID, an exact unique
        display name, or a search narrowed to one candidate is safe to accept.
        """

        query = self.choice_var.get().strip()
        if not query:
            return None
        exact_label = self._label_map.get(query)
        if exact_label is not None:
            return exact_label
        folded = query.casefold()
        exact_matches = tuple(
            option
            for option in self._label_map.values()
            if folded
            in {
                option.asset_id.casefold(),
                option.save_id.casefold(),
                option.name.casefold(),
            }
        )
        if len(exact_matches) == 1:
            return exact_matches[0]
        if len(self._visible_options) == 1:
            return self._visible_options[0]
        return None

    def _selected_index(self) -> int | None:
        selection = self.tree.selection()
        if not selection:
            return None
        return self._tree_indexes.get(selection[0])

    def _display_option(self, value: str) -> SkillOption:
        if self._catalog is None:
            return SkillOption(
                save_id=value,
                asset_id=short_skill_id(value),
                name="不明なスキル（保持）",
                detail="カタログ未読込・既存IDをそのまま保持",
                known=False,
                displayable=False,
            )
        option = option_for_skill_id(
            self._catalog,
            self.field,
            value,
            character_id=self._character_id,
            mastered_ids=self._mastered_ids,
        )
        if skill_identity(self.field, value) not in self._candidate_identity_set():
            detail = " / ".join(
                part
                for part in (option.detail, "候補外の既存値・そのまま保持")
                if part
            )
            option = replace(option, detail=detail, displayable=False)
        return option

    def _render_selected(self, select_index: int | None = None) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._tree_indexes.clear()
        for index, value in enumerate(self._ids):
            option = self._display_option(value)
            iid = f"skill-{index}"
            self._tree_indexes[iid] = index
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(option.name, option.detail, value),
                tags=("unknown",) if not option.known else (),
            )
        self._fit_tree_columns()
        if select_index is not None and 0 <= select_index < len(self._ids):
            iid = f"skill-{select_index}"
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        limit = "∞" if self.max_items is None else str(self.max_items)
        suffix = (
            "（既存値を保持）"
            if self.max_items is not None and len(self._ids) > self.max_items
            else ""
        )
        self.count_var.set(f"{len(self._ids)} / {limit}{suffix}")
        self._update_states()
        self._refresh_guidance()

    def _has_room(self) -> bool:
        return self.max_items is None or len(self._ids) < self.max_items

    def _update_states(self) -> None:
        has_catalog = self._catalog is not None and bool(self._skill_options)
        combo_state = "normal" if self._enabled and has_catalog else "disabled"
        self.combo.configure(state=combo_state)
        choice = self._resolved_choice()
        index = self._selected_index()
        can_insert = self._has_room() or index is not None
        if self._has_room():
            add_text = "追加"
        elif index is not None:
            add_text = "選択行と入れ替え"
        else:
            add_text = "置換対象を選択"
        self.add_button.configure(
            text=add_text,
            state=(
                "normal"
                if self._enabled and choice is not None and can_insert
                else "disabled"
            )
        )
        self.remove_button.configure(
            state="normal" if self._enabled and index is not None else "disabled"
        )
        self.up_button.configure(
            state="normal" if self._enabled and index is not None and index > 0 else "disabled"
        )
        self.down_button.configure(
            state=(
                "normal"
                if self._enabled and index is not None and index < len(self._ids) - 1
                else "disabled"
            )
        )
        if self.field == "passive_skills":
            self.internal_check.configure(state="disabled")
        try:
            self.tree.state(("!disabled",) if self._enabled else ("disabled",))
        except tk.TclError:
            # Some older themed Tk builds do not expose a disabled Treeview state.
            pass

    def _refresh_guidance(self) -> None:
        """Keep the current edit path visible instead of silently disabling it."""

        if not self._enabled:
            self.message_var.set("このパルは読み取り専用のため、スキルを変更できません。")
            return
        if self._catalog is None:
            self.message_var.set("スキル候補を読み込めません。")
            return
        if not self._skill_options:
            self.message_var.set(
                "このパルで使用可能と確認できた候補がありません。既存値はそのまま保持します。"
            )
            return
        if self._status_message is not None:
            self.message_var.set(self._status_message)
            return
        if not self._has_room():
            if self._selected_index() is None:
                self.message_var.set(
                    f"最大{self.max_items}件です。削除するか、入れ替える既存行を選択してください。"
                )
            else:
                self.message_var.set(
                    f"最大{self.max_items}件です。候補を選ぶと、選択中の行と入れ替えられます。"
                )
            return
        query = self.choice_var.get().strip()
        if not query:
            self.message_var.set("")
        elif self._resolved_choice() is not None:
            self.message_var.set("候補を1件に特定しました。「追加」またはEnterで反映できます。")
        elif self._visible_options:
            self.message_var.set(
                f"候補が{len(self._visible_options)}件あります。プルダウンから1件選択してください。"
            )
        else:
            self.message_var.set("一致する候補がありません。入力文字はIDとして保存されません。")

    def _reject(self, message: str) -> bool:
        self._clear_status()
        self.message_var.set(message)
        return False

    def _notify_changed(self) -> None:
        self.event_generate("<<SkillSelectionChanged>>", when="tail")

    def _append_option(self, option: SkillOption) -> bool:
        if not self._is_candidate_option(option):
            return self._reject(
                "このパルで使用可能と確認できないため、新規追加できません。"
            )
        identity = skill_identity(self.field, option.save_id)
        if identity in self._selected_identity_set():
            return self._reject("同じスキルは重複して追加できません。")
        if not self._has_room():
            return self._reject(f"この項目は最大{self.max_items}件までです。")
        self._clear_status()
        self._ids.append(option.save_id)
        self.message_var.set("")
        self.choice_var.set("")
        self._render_selected(select_index=len(self._ids) - 1)
        self._refresh_combo_values()
        self._notify_changed()
        return True

    def _replace_option(self, option: SkillOption, index: int) -> bool:
        if not self._is_candidate_option(option):
            return self._reject(
                "このパルで使用可能と確認できないため、入れ替えできません。"
            )
        if not 0 <= index < len(self._ids):
            return self._reject("入れ替える既存スキルを選択してください。")
        identity = skill_identity(self.field, option.save_id)
        identities = self._selected_identity_set()
        current_identity = skill_identity(self.field, self._ids[index])
        identities.discard(current_identity)
        if identity in identities:
            return self._reject("同じスキルは重複して追加できません。")
        self._status_message = "選択したスキルを入れ替えました。"
        self._status_index = index
        self._ids[index] = option.save_id
        self.choice_var.set("")
        self._render_selected(select_index=index)
        self._refresh_combo_values()
        self._notify_changed()
        return True

    def _on_add(self) -> None:
        if not self._enabled:
            return
        option = self._resolved_choice()
        if option is None:
            if self._visible_options:
                self._reject(
                    f"候補が{len(self._visible_options)}件あります。プルダウンから1件選択してください。"
                )
            else:
                self._reject(
                    "一致する候補がありません。入力文字はIDとして保存されません。"
                )
            self._update_states()
            return
        if self._has_room():
            self._append_option(option)
            return
        index = self._selected_index()
        if index is None:
            self._reject(
                f"最大{self.max_items}件です。削除するか、入れ替える既存行を選択してください。"
            )
            self._update_states()
            return
        self._replace_option(option, index)

    def _on_remove(self) -> None:
        index = self._selected_index()
        if not self._enabled or index is None:
            return
        self._clear_status()
        del self._ids[index]
        self.message_var.set("")
        next_index = min(index, len(self._ids) - 1) if self._ids else None
        self._render_selected(select_index=next_index)
        self._refresh_combo_values()
        self._notify_changed()

    def _move(self, offset: int) -> None:
        index = self._selected_index()
        if not self._enabled or index is None:
            return
        destination = index + offset
        if not 0 <= destination < len(self._ids):
            return
        self._clear_status()
        self._ids[index], self._ids[destination] = (
            self._ids[destination],
            self._ids[index],
        )
        self._render_selected(select_index=destination)
        self._notify_changed()

    def _on_up(self) -> None:
        self._move(-1)

    def _on_down(self) -> None:
        self._move(1)

    def _on_internal_changed(self) -> None:
        # Older callers may still invoke this method.  Always force the safe
        # state and rebuild the same species-scoped candidate list.
        self.internal_var.set(False)
        self._clear_status()
        self.choice_var.set("")
        self._rebuild_options()

    def _on_tree_selection(self, _event: tk.Event[Any] | None = None) -> None:
        if (
            self._status_message is not None
            and self._selected_index() != self._status_index
        ):
            self._clear_status()
        self._update_states()
        self._refresh_guidance()

    def _on_combo_key(self, event: tk.Event[Any]) -> None:
        if event.keysym not in {"Up", "Down", "Left", "Right", "Return", "Escape"}:
            self._clear_status()
            self._refresh_combo_values()

    def _on_combo_selected(self, _event: tk.Event[Any] | None = None) -> None:
        self._clear_status()
        self._update_states()
        self._refresh_guidance()

    def _on_return_key(self, _event: tk.Event[Any]) -> str:
        self._on_add()
        return "break"

    def _on_delete_key(self, _event: tk.Event[Any]) -> str:
        self._on_remove()
        return "break"
