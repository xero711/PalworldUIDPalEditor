"""Focused Tk GUI for UID-scoped Pal inspection and editing.

The GUI deliberately contains no save-format mutation logic.  Every edit is
validated by :mod:`uid_pal_editor.editing`, and every disk write is delegated
to :class:`uid_pal_editor.session.SaveSession` (or the verified backup helper).
This keeps the UI a thin safety boundary rather than a second editor engine.
"""

from __future__ import annotations

import json
import os
import re
import tkinter as tk
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Any

from .codec import decode_save
from .config import DEFAULT_TARGET_UID, TOOL_NAME, TOOL_VERSION, ToolConfig, load_config
from .discovery import (
    PlayerInfo,
    WorldInfo,
    discover_players,
    discover_worlds,
    enrich_players_from_backup,
    find_palserver_root,
)
from .identifiers import normalize_uid
from .game_limits import (
    calculate_pal_derived_stats,
    effective_max_level as progression_level_cap,
    exp_bounds_for_level,
)
from .numeric_editor import BoundedNumericEditor, NumericBounds, make_numeric_bounds
from .pal_picker import PalPickerDialog, build_pal_options
from .pal_icons import PalIconProvider
from .properties import json_safe
from .rounded_ui import RoundedCard
from .safety import create_backup, detect_palserver_processes, resolve_level_path
from .session import SaveSession, ServerRunningError
from .skill_picker import SkillMultiPicker
from .windows_theme import (
    ThemePalette,
    WindowsThemeState,
    apply_title_bar_theme,
    build_palette,
    detect_windows_theme,
)


TREE_COLUMNS = (
    "nickname",
    "character_id",
    "level",
    "passive_skills",
    "active_skills",
    "hp_iv",
    "attack_iv",
    "defense_iv",
    "awakening",
    "mutation",
    "location",
)

TREE_HEADINGS = {
    "nickname": "パル名 / ニックネーム",
    "character_id": "キャラクターID",
    "level": "レベル",
    "passive_skills": "パッシブスキル",
    "active_skills": "アクティブスキル",
    "hp_iv": "HP個体値",
    "attack_iv": "攻撃個体値",
    "defense_iv": "防御個体値",
    "awakening": "覚醒",
    "mutation": "突然変異 / 世界樹",
    "location": "所在",
}

TREE_WIDTHS = {
    "nickname": 120,
    "character_id": 155,
    "level": 50,
    "passive_skills": 150,
    "active_skills": 150,
    "hp_iv": 50,
    "attack_iv": 52,
    "defense_iv": 55,
    "awakening": 55,
    "mutation": 110,
    "location": 75,
}


# 180px label + 270px value + 19px frame padding.  Keeping this at 470 lets
# the complete Int64 range remain visible in the normal 49% edit pane at
# Windows 200%, while the existing inner scrollbar still covers narrow sashes.
DETAIL_FORM_MIN_WIDTH = 470
DETAIL_LABEL_MIN_WIDTH = 180
DETAIL_VALUE_MIN_WIDTH = 270
# The edit pane needs about 495 physical pixels at Windows 200% text scaling
# to show the portrait and Japanese action labels without an initial x-scroll.
INITIAL_LIST_PANE_RATIO = 0.51
SIGNED_INT64_MAX = 9_223_372_036_854_775_807
DERIVED_READONLY_FIELDS = frozenset(
    {"max_hp", "attack", "defense", "work_speed"}
)
DERIVED_PREVIEW_INPUT_FIELDS = frozenset(
    {
        "character_id",
        "level",
        "hp_iv",
        "attack_iv",
        "defense_iv",
        "condensation_rank",
        "soul_hp",
        "soul_attack",
        "soul_defense",
        "soul_work_speed",
        "friendship_points",
        "awakening",
        "passive_skills",
    }
)

# Palworld 1.0's complete EPalWorkSuitability roster.  Keep the save IDs in
# the same order as the game's work-suitability table while presenting the
# player-facing Japanese names in both GUI implementations.
WORK_SUITABILITY_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("EmitFlame", "火おこし"),
    ("Watering", "水やり"),
    ("Seeding", "種まき"),
    ("GenerateElectricity", "発電"),
    ("Handcraft", "手作業"),
    ("Collection", "採集"),
    ("Deforest", "伐採"),
    ("Mining", "採掘"),
    ("OilExtraction", "原油抽出"),
    ("ProductMedicine", "製薬"),
    ("Cool", "冷却"),
    ("Transport", "運搬"),
    ("MonsterFarm", "牧場"),
)
WORK_SUITABILITY_MAX_RANK = 10


def _numeric_bounds_for(field: str, config: ToolConfig) -> NumericBounds:
    """Return the same finite limits enforced by the save mutation layer."""

    integer = True
    resolution: int | str = 1
    if field == "level":
        minimum, maximum = 1, config.max_level
    elif field == "exp":
        minimum, maximum = 0, config.max_exp
    elif field in {"hp", "max_hp"}:
        minimum, maximum = 0, config.max_hp
        integer, resolution = False, "0.001"
    elif field in {"attack", "defense", "work_speed"}:
        minimum, maximum = 0, SIGNED_INT64_MAX
        integer, resolution = False, "0.001"
    elif field == "friendship_points":
        minimum, maximum = 0, config.max_friendship_points
    elif field == "favorite_index":
        minimum, maximum = 0, 3
    elif field in {"hp_iv", "melee_iv", "attack_iv", "defense_iv"}:
        minimum, maximum = 0, min(100, config.max_iv)
    elif field == "condensation_rank":
        minimum, maximum = 1, min(5, config.max_condensation_rank)
    elif field in {"soul_hp", "soul_attack", "soul_defense", "soul_work_speed"}:
        minimum, maximum = 0, min(20, config.max_soul_rank)
    else:
        raise KeyError(f"数値範囲が未定義のフィールドです: {field}")
    return make_numeric_bounds(
        minimum,
        maximum,
        integer=integer,
        resolution=resolution,
    )


def _canonical_numeric_display(field: str, value: Any, config: ToolConfig) -> str:
    """Format a saved number exactly as its bounded editor will display it."""

    if value is None or str(value).strip() == "":
        return ""
    bounds = _numeric_bounds_for(field, config)
    if field == "friendship_points":
        try:
            if int(value) > int(bounds.maximum):
                return str(value)
        except (TypeError, ValueError):
            return str(value)
    try:
        return bounds.format(value)
    except (TypeError, ValueError):
        # Future/legacy friendship values above today's safe edit ceiling are
        # preserved byte-for-byte and shown read-only instead of being clamped.
        return str(value)


def _initial_window_geometry(screen_width: int, screen_height: int) -> str:
    """Return a centred, screen-bounded initial geometry for the editor."""

    screen_width = max(1, int(screen_width))
    screen_height = max(1, int(screen_height))
    usable_width = max(1, screen_width - min(48, screen_width - 1))
    usable_height = max(1, screen_height - min(72, screen_height - 1))
    width = min(1680, max(1040, int(screen_width * 0.90)), usable_width)
    height = min(1000, max(700, int(screen_height * 0.90)), usable_height)
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // 2)
    return f"{width}x{height}+{x}+{y}"

LOCATION_LABELS = {
    "Party": "手持ち",
    "PalBox": "パルボックス",
    "BaseWorker": "拠点配置",
    "Other": "その他",
    "Unslotted": "未配置",
}

LOCATION_FILTERS = (
    "すべて",
    "手持ち",
    "パルボックス",
    "拠点配置",
    "その他",
    "未配置",
)

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}

OWNERSHIP_REASON_LABELS = {
    "owner_uid+player_container": "所有者UIDとプレイヤーコンテナが一致",
    "player_container_owner_missing": "プレイヤーコンテナ一致・所有者UIDなし",
    "player_container_owner_conflict": "プレイヤーコンテナ一致・所有者UID競合",
    "owner_uid+guild_base_worker": "所有者UID一致・ギルド拠点配置",
    "owner_uid": "所有者UID一致",
    "guild_base_worker+old_owner_history": "ギルド拠点配置・過去所有履歴",
    "guild_base_worker_owner_conflict": "ギルド拠点配置・所有者UID競合",
    "guild_base_worker_shared": "ギルド拠点の共有パルと推定",
}


def _location_label(value: Any) -> str:
    text = "" if value is None else str(value)
    return LOCATION_LABELS.get(text, text)


def _ownership_reason_label(value: Any) -> str:
    text = "" if value is None else str(value)
    return OWNERSHIP_REASON_LABELS.get(text, text)


# field, label, parser, raw save keys.  Optional properties are enabled only
# when the actual Pal structure contains one of the named keys.  This prevents
# the GUI from presenting an unsupported field as writable and inventing save
# structures that were not present in the source.
FIELD_SECTIONS: tuple[tuple[str, tuple[tuple[str, str, str, tuple[str, ...]], ...]], ...] = (
    (
        "基本情報・ステータス",
        (
            ("nickname", "ニックネーム", "text", ("NickName", "Nickname")),
            ("character_id", "キャラクターID / パルID", "text", ("CharacterID",)),
            ("level", "レベル", "int", ("Level",)),
            ("exp", "経験値", "int", ("Exp",)),
            ("hp", "現在HP（最大HPまで）", "number", ("Hp", "HP")),
            (
                "max_hp",
                "最大HP（ゲーム計算・読取専用）",
                "number",
                ("MaxHP", "MaxHp"),
            ),
            (
                "attack",
                "攻撃力（ゲーム計算・読取専用）",
                "number",
                ("Attack", "ShotAttack"),
            ),
            (
                "defense",
                "防御力（ゲーム計算・読取専用）",
                "number",
                ("Defense", "Defence"),
            ),
            (
                "work_speed",
                "作業速度（ゲーム計算・読取専用）",
                "number",
                ("WorkSpeed", "CraftSpeed"),
            ),
            ("gender", "性別", "text", ("Gender",)),
        ),
    ),
    (
        "スキル・技（名前から選択）",
        (
            ("passive_skills", "パッシブスキル", "list", ("PassiveSkillList",)),
            ("active_skills", "アクティブスキル / 装備技", "list", ("EquipWaza",)),
            ("mastered_skills", "習得済みスキル", "list", ("MasteredWaza",)),
        ),
    ),
    (
        "Palworld 1.0 追加特性",
        (
            ("awakening", "覚醒", "bool", ("bIsAwakening",)),
            (
                "friendship_points",
                "親密度ポイント",
                "int",
                ("FriendshipPoint",),
            ),
            ("favorite_index", "お気に入り / ロック番号", "int", ("FavoriteIndex",)),
            ("is_rare_pal", "ラッキー / 希少パル", "bool", ("IsRarePal",)),
            (
                "is_imported_character",
                "インポートキャラクター / DNA",
                "bool",
                ("bImportedCharacter",),
            ),
        ),
    ),
    (
        "個体値・ランク",
        (
            ("hp_iv", "HP個体値", "int", ("Talent_HP",)),
            ("melee_iv", "近接個体値", "int", ("Talent_Melee",)),
            ("attack_iv", "攻撃個体値 / 射撃個体値", "int", ("Talent_Shot", "Talent_Attack")),
            ("defense_iv", "防御個体値", "int", ("Talent_Defense", "Talent_Defence")),
            ("condensation_rank", "濃縮ランク", "int", ("Rank",)),
            ("soul_hp", "ソウル強化: HP", "int", ("Rank_HP",)),
            ("soul_attack", "ソウル強化: 攻撃", "int", ("Rank_Attack",)),
            ("soul_defense", "ソウル強化: 防御", "int", ("Rank_Defence", "Rank_Defense")),
            ("soul_work_speed", "ソウル強化: 作業速度", "int", ("Rank_CraftSpeed", "Rank_WorkSpeed")),
        ),
    ),
    (
        "作業適性",
        (
            (
                "work_suitability",
                "全作業適性（0～10）",
                "json",
                ("GotWorkSuitabilityAddRankList",),
            ),
        ),
    ),
)

FIELD_KINDS = {
    field: kind
    for _section, definitions in FIELD_SECTIONS
    for field, _label, kind, _raw_keys in definitions
}

FIELD_LABELS = {
    field: label
    for _section, definitions in FIELD_SECTIONS
    for field, label, _kind, _raw_keys in definitions
}

FIELD_RAW_KEYS = {
    field: raw_keys
    for _section, definitions in FIELD_SECTIONS
    for field, _label, _kind, raw_keys in definitions
}

# These fields have a stable construction rule in editing.py.  Enabling them
# when absent is deliberate; no other scalar property is ever invented.
CREATABLE_UI_FIELDS = {
    "nickname",
    "passive_skills",
    "active_skills",
    "mastered_skills",
    "condensation_rank",
    "soul_hp",
    "soul_attack",
    "soul_defense",
    "soul_work_speed",
    "awakening",
    "friendship_points",
    "work_suitability",
}


def _snapshot(record: Any, catalog: Any = None) -> dict[str, Any]:
    # Import lazily so importing the CLI remains cheap and headless-friendly.
    from .editing import snapshot_pal

    value = snapshot_pal(record, catalog=catalog)
    if not isinstance(value, dict):
        raise TypeError("snapshot_pal()はマッピング形式の値を返す必要があります")
    # Older development snapshots briefly used a nested ``fields`` member.
    # Accepting it here costs nothing and keeps the GUI tolerant of either API.
    nested = value.get("fields")
    if isinstance(nested, dict):
        return {**value, **nested}
    return value


def _short_list(value: Any, *, limit: int = 72) -> str:
    if isinstance(value, (list, tuple)):
        text = ", ".join(str(item) for item in value)
    elif value is None:
        text = ""
    else:
        text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _display_value(value: Any, kind: str, *, field: str | None = None) -> str:
    if value is None:
        return ""
    if kind == "list":
        return "\n".join(str(item) for item in value)
    if kind == "json":
        return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    if kind == "bool" and isinstance(value, bool):
        return "はい" if value else "いいえ"
    if field == "gender" and isinstance(value, str):
        short = value.rsplit("::", 1)[-1].casefold()
        if short == "male":
            return "オス"
        if short == "female":
            return "メス"
    return str(value)


def _parse_number(text: str) -> int | float:
    value = text.strip()
    if not value:
        raise ValueError("数値を空欄にはできません")
    try:
        exact = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"数値が正しくありません: {text!r}") from exc
    if not exact.is_finite():
        raise ValueError(f"有限の数値を入力してください: {text!r}")
    # BoundedNumericEditor displays decimal fields with their resolution
    # (for example ``9223372036854775807.000``).  Converting that text straight
    # to float would round past signed Int64.  Preserve every mathematically
    # integral value as an exact Python int before backend validation.
    if exact == exact.to_integral_value():
        return int(exact)
    number = float(exact)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"有限の数値を入力してください: {text!r}")
    return number


def _parse_field(field: str, text: str) -> Any:
    kind = FIELD_KINDS[field]
    label = FIELD_LABELS.get(field, field)
    if kind == "text":
        value = text.strip()
        if field == "gender":
            return {"オス": "Male", "メス": "Female"}.get(value, value)
        return value
    if kind == "int":
        value = text.strip()
        if not value:
            raise ValueError(f"{label}を空欄にはできません")
        try:
            return int(value, 10)
        except ValueError as exc:
            raise ValueError(f"{label}は整数で入力してください") from exc
    if kind == "number":
        return _parse_number(text)
    if kind == "bool":
        value = text.strip().casefold()
        if value in {"true", "1", "yes", "on", "はい"}:
            return True
        if value in {"false", "0", "no", "off", "いいえ"}:
            return False
        raise ValueError(f"{label}は「はい」または「いいえ」を選択してください")
    if kind == "list":
        return [item.strip() for item in re.split(r"[,;\r\n]+", text) if item.strip()]
    if kind == "json":
        try:
            value = json.loads(text or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label}のJSONが正しくありません: {exc}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{label}のJSONはオブジェクト形式で入力してください")
        return value
    raise ValueError(f"未対応の編集項目です: {label}")


def _snapshot_with_draft_values(
    snapshot: dict[str, Any], draft: dict[str, str]
) -> dict[str, Any]:
    """Project valid draft text without mutating the persisted snapshot.

    Numeric bounds must be calculated from the restored draft *before* a
    bounded widget receives that text.  Otherwise a draft EXP/HP value is
    silently clamped against the previously saved level when the user returns
    to a Pal after selecting another row.
    """

    projected = dict(snapshot)
    for field, text in draft.items():
        if field not in FIELD_KINDS:
            continue
        try:
            projected[field] = _parse_field(field, text)
        except (TypeError, ValueError, json.JSONDecodeError):
            # Keep the last persisted value for incomplete hand input.  The
            # normal apply-time validator will still report the invalid draft.
            continue
    return projected


def _japanese_user_text(value: Any) -> str:
    """Translate engine validation text at the GUI boundary.

    Save keys and identifiers remain unchanged; only explanatory prose shown
    to the user is localized.
    """

    text = str(value)
    exact = {
        "SaveParameter is not mutable": "SaveParameterを変更できません",
        "fields must be a JSON object": "fieldsはJSONオブジェクト形式で指定してください",
        "gender must be Male or Female": "性別はオスまたはメスを指定してください",
        "work_suitability must be a JSON object": "作業適性はJSONオブジェクト形式で指定してください",
        "Pal patch must be a JSON object": "パルの変更内容はJSONオブジェクト形式で指定してください",
        "ID-keyed import values must be JSON objects": "IDをキーにしたインポート値はJSONオブジェクト形式で指定してください",
        "Every import item must be a JSON object": "インポートする各項目はJSONオブジェクト形式で指定してください",
        "Import target_player_uid does not match the active target UID": "インポートJSONのtarget_player_uidが選択中の対象UIDと一致しません",
        "level is required to validate Palworld 1.0 EXP": "Palworld 1.0の経験値を検証するにはレベルが必要です",
        "exp is required to validate Palworld 1.0 progression": "Palworld 1.0の進行度を検証するには経験値が必要です",
        "hp is read-only because this Pal's game-calculated maximum cannot be determined safely": "このパルのゲーム計算上の最大HPを安全に確定できないため、現在HPは読取専用です",
        "configured max exp is below the level-1 Pal EXP threshold": "設定した経験値上限がレベル1の必要経験値を下回っています",
        "Pal EXP thresholds are unavailable": "パルの経験値テーブルを利用できません",
    }
    if text in exact:
        return exact[text]

    replacements = (
        ("Conflicting values supplied for ", "同じ項目に競合する値が指定されています: "),
        ("Unknown IV/Talent field: ", "不明な個体値／才能項目です: "),
        ("Unknown Soul/Rank field: ", "不明なソウル／ランク項目です: "),
        ("Unknown or read-only JSON field: ", "不明または読取専用のJSON項目です: "),
        ("Unknown CharacterID: ", "不明なキャラクターIDです: "),
        ("Unknown passive skill ID: ", "不明なパッシブスキルIDです: "),
        ("Unknown active skill ID: ", "不明なアクティブスキルIDです: "),
        ("Unknown work_suitability key: ", "不明な作業適性キーです: "),
        ("Unsupported field: ", "未対応の項目です: "),
        ("Unsupported import schema_version: ", "未対応のインポートschema_versionです: "),
        ("Cannot update ", "更新できません: "),
        (" does not match the selected Pal", " が選択したパルと一致しません"),
        (" does not match target owner ", " が対象所有者と一致しません: "),
        (" no longer matches the live Pal slot", " が現在のパルスロットと一致しません"),
        (" must be a JSON object", " はJSONオブジェクト形式で指定してください"),
        (" must be a JSON array", " はJSON配列で指定してください"),
        (" must be a JSON boolean", " はJSONの真偽値で指定してください"),
        (" must be an integer", " は整数で指定してください"),
        (" must be numeric", " は数値で指定してください"),
        (" must be a string", " は文字列で指定してください"),
        (" must be finite", " は有限の数値で指定してください"),
        (" cannot be empty", " は空欄にできません"),
        (" cannot contain a NUL character", " にNUL文字は使用できません"),
        (
            " is calculated by Palworld 1.0 and is read-only; edit Level, IV, Soul, condensation, friendship, awakening, or passives instead",
            " はPalworld 1.0のゲーム計算値で直接編集できません。レベル、個体値、ソウル、濃縮、親密度、覚醒、またはパッシブを変更してください",
        ),
        (" is read-only", " は読取専用です"),
        (" is absent; this field will not be invented", " が存在しないため、この項目は新規作成しません"),
    )
    for source, translated in replacements:
        text = text.replace(source, translated)
    text = re.sub(
        r"^(\S+) must be between (.+), got (.+)$",
        r"\1 は \2 の範囲で指定してください。入力値: \3",
        text,
    )
    text = re.sub(
        r"^(\S+) must be between (.+)$",
        r"\1 は \2 の範囲で指定してください",
        text,
    )
    text = re.sub(
        r"^EXP threshold is unavailable for level (\d+)$",
        r"レベル\1の必要経験値を取得できません",
        text,
    )
    text = re.sub(
        r"^exp must be (\d+)\.\.(\d+) for level (\d+) in this Palworld build$",
        r"このPalworldビルドでは、レベル\3の経験値を\1～\2の範囲で指定してください",
        text,
    )
    text = re.sub(
        r"^level (\d+) requires EXP (\d+), which exceeds configured max_exp (\d+)$",
        r"レベル\1には経験値\2が必要ですが、設定上限\3を超えています",
        text,
    )
    text = re.sub(
        r"^current hp \(([^)]+)\) cannot exceed this Pal's game-calculated maximum \((\d+)\) after these changes; include hp at or below (\d+) in the same edit$",
        r"変更後の現在HP（\1）がゲーム計算上の最大HP（\2）を超えます。同じ編集で現在HPを\3以下にしてください",
        text,
    )
    for field, label in sorted(FIELD_LABELS.items(), key=lambda item: -len(item[0])):
        text = re.sub(
            rf"(?<![A-Za-z0-9_]){re.escape(field)}(?![A-Za-z0-9_])",
            label,
            text,
        )
    return text


class WorkSuitabilityEditor(ttk.Frame):
    """Compact selector for every Palworld 1.0 work suitability.

    A read-only spinbox prevents free-form JSON mistakes while still allowing
    each of the 13 save IDs to be chosen independently from 0 through 10.
    The surrounding GUI continues to exchange canonical JSON text with its
    existing draft/import pipeline, so validation remains centralized in
    :mod:`uid_pal_editor.editing`.
    """

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self._enabled = True
        self._variables: dict[str, tk.StringVar] = {}
        self._spinboxes: dict[str, ttk.Spinbox] = {}
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=0)

        ttk.Label(
            self,
            text="各項目を0～10から選択（10が上限）",
            style="Readonly.TLabel",
            justify=tk.LEFT,
        ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))

        choices = tuple(str(rank) for rank in range(WORK_SUITABILITY_MAX_RANK + 1))
        for row, (work_id, display_name) in enumerate(
            WORK_SUITABILITY_DEFINITIONS,
            start=1,
        ):
            ttk.Label(
                self,
                text=f"{display_name}  ({work_id})",
                justify=tk.LEFT,
            ).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
            variable = tk.StringVar(self, value="0")
            spinbox = ttk.Spinbox(
                self,
                values=choices,
                textvariable=variable,
                width=5,
                justify=tk.RIGHT,
                state="readonly",
                wrap=False,
            )
            spinbox.grid(row=row, column=1, sticky="e", pady=2)
            self._variables[work_id] = variable
            self._spinboxes[work_id] = spinbox

    def get_values(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for work_id, _display_name in WORK_SUITABILITY_DEFINITIONS:
            text = self._variables[work_id].get().strip()
            try:
                rank = int(text, 10)
            except ValueError as exc:
                raise ValueError(f"作業適性{work_id}は整数で指定してください") from exc
            if not 0 <= rank <= WORK_SUITABILITY_MAX_RANK:
                raise ValueError(
                    f"作業適性{work_id}は0～{WORK_SUITABILITY_MAX_RANK}で指定してください"
                )
            values[work_id] = rank
        return values

    def get_text(self) -> str:
        return json.dumps(
            self.get_values(),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )

    def set_text(self, value: Any) -> None:
        if isinstance(value, str):
            try:
                parsed = json.loads(value or "{}")
            except json.JSONDecodeError:
                parsed = {}
        else:
            parsed = value
        if not isinstance(parsed, dict):
            parsed = {}
        for work_id, _display_name in WORK_SUITABILITY_DEFINITIONS:
            rank = parsed.get(work_id, 0)
            if isinstance(rank, bool) or not isinstance(rank, int):
                rank = 0
            rank = max(0, min(WORK_SUITABILITY_MAX_RANK, rank))
            self._variables[work_id].set(str(rank))

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        state = "readonly" if self._enabled else "disabled"
        for spinbox in self._spinboxes.values():
            spinbox.configure(state=state)

    def is_enabled(self) -> bool:
        return self._enabled


class UIDPalEditorApp:
    """Tk application shell; save safety remains in :class:`SaveSession`."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        initial_save: str | Path | None = None,
        initial_uid: str = DEFAULT_TARGET_UID,
    ) -> None:
        self.root = root
        self.session: SaveSession | None = None
        self._tree_records: dict[str, Any] = {}
        self._instance_tree_ids: dict[str, str] = {}
        self._detail_record: Any | None = None
        self._form_snapshot: dict[str, Any] = {}
        self._form_baseline_text: dict[str, str] = {}
        self._drafts: dict[str, dict[str, str]] = {}
        self._loading_detail = False
        self._busy = False
        self._suppress_source_events = False
        self._worlds_by_label: dict[str, WorldInfo] = {}
        self._players_by_label: dict[str, PlayerInfo] = {}
        self._theme_state: WindowsThemeState | None = None
        self._theme_palette: ThemePalette | None = None
        self._theme_after_id: str | None = None
        self._pal_picker_dialog: PalPickerDialog | None = None
        self._tree_images: dict[str, tk.PhotoImage] = {}
        self._portrait_image: tk.PhotoImage | None = None
        self.icon_provider = PalIconProvider(self.root)

        initial_path = Path(initial_save).expanduser() if initial_save else None
        detected_server_root = find_palserver_root(initial_path or Path.cwd())

        self.server_var = tk.StringVar(value=str(detected_server_root or ""))
        self.world_var = tk.StringVar()
        self.player_var = tk.StringVar()
        self.selected_user_info_var = tk.StringVar(
            value="ユーザーを選択してください。"
        )
        self.save_var = tk.StringVar(value=str(initial_save or ""))
        self.uid_var = tk.StringVar(value=str(initial_uid or DEFAULT_TARGET_UID))
        self.status_var = tk.StringVar(value="セーブ未読込")
        self.server_warning_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="詳細を表示するパルを選択してください。")
        self.search_var = tk.StringVar()
        self.location_filter_var = tk.StringVar(value="すべて")
        self.visible_count_var = tk.StringVar(value="0体")
        self.pal_title_var = tk.StringVar(value="パルを選択してください")
        self.pal_id_var = tk.StringVar()
        self.pal_summary_var = tk.StringVar()
        self.field_vars: dict[str, tk.StringVar] = {}
        self.field_widgets: dict[str, tk.Misc] = {}
        self.field_texts: dict[str, tk.Text] = {}
        self.numeric_editors: dict[str, BoundedNumericEditor] = {}
        self.skill_editors: dict[str, SkillMultiPicker] = {}
        self.work_suitability_editor: WorkSuitabilityEditor | None = None
        self._legacy_locked_numeric_fields: set[str] = set()
        self._baseline_legacy_locked_numeric_fields: set[str] = set()
        self._derived_stats: dict[str, int | None] = {}
        self._refreshing_derived_preview = False
        self._base_mode_text = ""
        self._character_label_to_id: dict[str, str] = {}
        self._character_id_to_label: dict[str, str] = {}
        self.readonly_vars: dict[str, tk.StringVar] = {}
        self.action_buttons: list[ttk.Button] = []
        self.source_controls: list[tuple[tk.Widget, str]] = []
        self._source_details_visible = False
        self._log_visible = False
        self._initial_sash_set = False
        self._header_resize_after_id: str | None = None

        self._configure_root()
        self._build_ui()
        self._clear_detail()
        self.save_var.trace_add("write", self._on_source_variable_changed)
        self.uid_var.trace_add("write", self._on_source_variable_changed)
        self.search_var.trace_add("write", self._on_pal_filter_changed)
        self.location_filter_var.trace_add("write", self._on_pal_filter_changed)
        self._apply_windows_theme(force=True)
        self._theme_after_id = self.root.after(2000, self._poll_windows_theme)
        self.root.bind("<FocusIn>", self._on_root_focus, add="+")
        self._refresh_worlds(preferred_level=initial_path, quiet=True)
        self._set_session_actions(False)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._log(f"{TOOL_NAME} {TOOL_VERSION}")

    def _configure_root(self) -> None:
        self.root.title(f"パルワールド UID パルエディター {TOOL_VERSION}")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.root.geometry(_initial_window_geometry(screen_width, screen_height))
        self.root.minsize(
            min(1120, max(320, screen_width - 48), screen_width),
            min(720, max(320, screen_height - 72), screen_height),
        )
        self.root.option_add("*tearOff", False)

        self.style = ttk.Style(self.root)
        self.style.configure("Treeview", rowheight=72)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=8)
        outer.grid(row=0, column=0, sticky="nsew")
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)
        self.outer_frame = outer

        header_shell = ttk.Frame(outer)
        header_shell.grid(row=0, column=0, sticky="ew")
        header_shell.columnconfigure(0, weight=1)
        self.header_canvas = tk.Canvas(
            header_shell,
            height=240,
            highlightthickness=0,
            borderwidth=0,
        )
        # This Canvas is between top-level cards, not inside one.  It must use
        # the app background so rounded corners do not acquire a surface halo.
        self.header_canvas._uid_editor_background_role = "background"  # type: ignore[attr-defined]
        self.header_canvas.grid(row=0, column=0, sticky="ew")
        self.header_scrollbar = ttk.Scrollbar(
            header_shell,
            orient=tk.VERTICAL,
            command=self.header_canvas.yview,
        )
        self.header_scrollbar.grid(row=0, column=1, sticky="ns")
        self.header_content = ttk.Frame(self.header_canvas)
        self.header_content.columnconfigure(0, weight=1)
        self._header_window = self.header_canvas.create_window(
            (0, 0),
            window=self.header_content,
            anchor="nw",
        )
        self.header_canvas.configure(yscrollcommand=self.header_scrollbar.set)

        self.source_card = RoundedCard(
            self.header_content,
            title="サーバーワールドとユーザー",
            radius=16,
            padding=8,
        )
        self.source_card.grid(row=0, column=0, sticky="ew")
        source = self.source_card.body
        source.columnconfigure(1, weight=1)

        ttk.Label(source, text="PalServerフォルダー").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=2
        )
        self.server_entry = ttk.Entry(source, textvariable=self.server_var)
        self.server_entry.grid(row=0, column=1, sticky="ew", pady=2)
        self.server_browse_button = ttk.Button(
            source, text="参照\u2026", command=self._browse_server_root
        )
        self.server_browse_button.grid(row=0, column=2, padx=(6, 0), pady=2)
        self.world_refresh_button = ttk.Button(
            source, text="ワールドを検索", command=self._refresh_worlds
        )
        self.world_refresh_button.grid(row=0, column=3, padx=(6, 0), pady=2)

        ttk.Label(source, text="ワールド").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=2
        )
        self.world_combo = ttk.Combobox(
            source, textvariable=self.world_var, state="readonly"
        )
        self.world_combo.grid(row=1, column=1, columnspan=3, sticky="ew", pady=2)
        self.world_combo.bind("<<ComboboxSelected>>", self._on_world_selected)

        ttk.Label(source, text="ユーザー").grid(
            row=2, column=0, sticky="w", padx=(0, 6), pady=2
        )
        self.player_combo = ttk.Combobox(
            source, textvariable=self.player_var, state="readonly"
        )
        self.player_combo.grid(row=2, column=1, sticky="ew", pady=2)
        self.player_combo.bind("<<ComboboxSelected>>", self._on_player_selected)
        user_actions = ttk.Frame(source)
        user_actions.grid(row=2, column=2, columnspan=2, sticky="e", padx=(6, 0), pady=2)
        self.read_players_button = ttk.Button(
            user_actions,
            text="ユーザー情報を読み込む",
            command=self._read_player_names,
        )
        self.read_players_button.pack(side="left")
        self.source_details_button = ttk.Button(
            user_actions,
            text="詳細設定を表示",
            command=self._toggle_source_details,
        )
        self.source_details_button.pack(side="left", padx=(6, 0))

        self.selected_user_info_label = ttk.Label(
            source,
            textvariable=self.selected_user_info_var,
            style="Readonly.TLabel",
            wraplength=1200,
        )
        self.selected_user_info_label.grid(
            row=3, column=1, columnspan=3, sticky="ew", pady=(1, 3)
        )
        self._bind_label_wrap(self.selected_user_info_label, minimum=180)
        ttk.Label(source, text="選択ユーザー情報").grid(
            row=3, column=0, sticky="nw", padx=(0, 6), pady=(1, 3)
        )

        self.source_advanced = ttk.Frame(source, padding=(0, 3, 0, 0))
        self.source_advanced.grid(row=4, column=0, columnspan=4, sticky="ew")
        self.source_advanced.columnconfigure(1, weight=1)

        ttk.Label(self.source_advanced, text="選択中のLevel.sav").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=2
        )
        self.save_entry = ttk.Entry(self.source_advanced, textvariable=self.save_var)
        self.save_entry.grid(row=0, column=1, sticky="ew", pady=2)
        self.browse_button = ttk.Button(
            self.source_advanced, text="参照\u2026", command=self._browse_save
        )
        self.browse_button.grid(row=0, column=2, padx=(6, 0), pady=2)

        ttk.Label(self.source_advanced, text="対象プレイヤーUID").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=2
        )
        self.uid_entry = ttk.Entry(self.source_advanced, textvariable=self.uid_var)
        self.uid_entry.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        self.source_advanced.grid_remove()

        self.server_warning_label = ttk.Label(
            source,
            textvariable=self.server_warning_var,
            style="Warning.TLabel",
            wraplength=1250,
        )
        self.server_warning_label.grid(
            row=5,
            column=0,
            columnspan=4,
            sticky="ew",
            pady=(4, 0),
        )
        self._bind_label_wrap(self.server_warning_label, minimum=220)

        self.source_controls = [
            (self.server_entry, "normal"),
            (self.server_browse_button, "normal"),
            (self.world_refresh_button, "normal"),
            (self.world_combo, "readonly"),
            (self.player_combo, "readonly"),
            (self.read_players_button, "normal"),
            (self.save_entry, "normal"),
            (self.browse_button, "normal"),
            (self.uid_entry, "normal"),
        ]

        self.actions_card = RoundedCard(
            self.header_content,
            radius=14,
            inset=5,
            padding=(8, 6),
        )
        self.actions_card.grid(row=1, column=0, sticky="ew", pady=7)
        actions = self.actions_card.body
        actions.columnconfigure(0, weight=1)
        primary_actions = ttk.Frame(actions)
        primary_actions.grid(row=0, column=0, sticky="w")
        self.load_button = ttk.Button(
            primary_actions, text="セーブを読み込む", command=self._load_save
        )
        self.load_button.pack(side="left")
        self.backup_button = ttk.Button(
            primary_actions, text="バックアップを作成", command=self._create_backup
        )
        self.backup_button.pack(side="left", padx=(6, 0))
        self.export_button = ttk.Button(
            primary_actions, text="JSONエクスポート", command=self._export_json
        )
        self.export_button.pack(side="left", padx=(6, 0))
        self.import_button = ttk.Button(
            primary_actions, text="JSONインポート", command=self._import_json
        )
        self.import_button.pack(side="left", padx=(6, 0))

        secondary_actions = ttk.Frame(actions)
        secondary_actions.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.save_button = ttk.Button(
            secondary_actions, text="変更を保存", command=self._save_changes
        )
        self.save_button.pack(side="left")
        self.diff_button = ttk.Button(
            secondary_actions, text="差分を表示", command=self._view_differences
        )
        self.diff_button.pack(side="left", padx=(6, 0))
        self.log_toggle_button = ttk.Button(
            secondary_actions, text="ログを表示", command=self._toggle_log
        )
        self.log_toggle_button.pack(side="left", padx=(6, 0))

        self.status_label = ttk.Label(
            actions,
            textvariable=self.status_var,
            justify=tk.LEFT,
            wraplength=800,
        )
        self.status_label.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self._bind_label_wrap(self.status_label, minimum=220)

        self.action_buttons = [
            self.export_button,
            self.import_button,
            self.save_button,
            self.diff_button,
        ]

        pane = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        pane.grid(row=1, column=0, sticky="nsew")
        self.main_pane = pane

        self.table_card = RoundedCard(
            pane,
            title="所有パル一覧",
            radius=16,
            padding=5,
            expand=True,
        )
        table_frame = self.table_card.body
        table_frame.rowconfigure(1, weight=1)
        table_frame.columnconfigure(0, weight=1)
        pane.add(self.table_card, weight=54)

        filters = ttk.Frame(table_frame)
        filters.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        filters.columnconfigure(1, weight=1)
        ttk.Label(filters, text="パルを検索").grid(row=0, column=0, sticky="w")
        self.search_entry = ttk.Entry(filters, textvariable=self.search_var)
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(6, 10))
        ttk.Label(filters, text="場所").grid(row=0, column=2, sticky="w")
        self.location_filter_combo = ttk.Combobox(
            filters,
            textvariable=self.location_filter_var,
            values=LOCATION_FILTERS,
            state="readonly",
            width=12,
        )
        self.location_filter_combo.grid(row=0, column=3, sticky="e", padx=(6, 10))
        ttk.Label(filters, textvariable=self.visible_count_var, style="Readonly.TLabel").grid(
            row=0, column=4, sticky="e"
        )

        self.tree = ttk.Treeview(
            table_frame,
            columns=TREE_COLUMNS,
            show=("tree", "headings"),
            selectmode="browse",
            height=7,
        )
        self.tree.heading("#0", text="アイコン")
        # A Treeview reserves indentation space in the tree column even for
        # root-level rows.  A 72 px column therefore lets a 64 px Pal icon
        # extend into the following nickname column.  Keep enough room for the
        # native indent plus visible breathing space around the icon.
        self.tree.column("#0", width=96, minwidth=96, stretch=False, anchor=tk.CENTER)
        heading_font = tkfont.nametofont("TkHeadingFont", root=self.root)
        for column in TREE_COLUMNS:
            self.tree.heading(column, text=TREE_HEADINGS[column])
            anchor = tk.CENTER if column in {"level", "hp_iv", "attack_iv", "defense_iv"} else tk.W
            # Never let ttk compress a Japanese heading into ellipsis.  The
            # table already has a horizontal scrollbar, so preserving the
            # complete label is preferable to hiding its meaning.
            heading_minwidth = heading_font.measure(TREE_HEADINGS[column]) + 26
            self.tree.column(
                column,
                width=max(TREE_WIDTHS[column], heading_minwidth),
                minwidth=heading_minwidth,
                stretch=column in {"nickname", "character_id", "passive_skills", "active_skills"},
                anchor=anchor,
            )
        self.tree.tag_configure("readonly", foreground="#777777")
        self.tree.tag_configure("draft", background="#fff4cc")
        self.tree.grid(row=1, column=0, sticky="nsew")
        tree_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        tree_y.grid(row=1, column=1, sticky="ns")
        tree_x = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        tree_x.grid(row=2, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        self.detail_card = RoundedCard(
            pane,
            title="パル編集",
            radius=16,
            padding=4,
            expand=True,
        )
        detail_shell = self.detail_card.body
        detail_shell.rowconfigure(0, weight=1)
        detail_shell.columnconfigure(0, weight=1)
        pane.add(self.detail_card, weight=46)
        self._build_detail_panel(detail_shell)

        self.log_frame = RoundedCard(
            outer,
            title="ログ",
            radius=14,
            padding=4,
        )
        self.log_frame.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        log_body = self.log_frame.body
        log_body.columnconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_body,
            height=4,
            wrap="word",
            state="disabled",
            font=("Yu Gothic UI", 9),
        )
        self.log_text.grid(row=0, column=0, sticky="ew")
        log_scroll = ttk.Scrollbar(log_body, orient=tk.VERTICAL, command=self.log_text.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_frame.grid_remove()
        self.header_content.bind(
            "<Configure>",
            self._schedule_header_resize,
            add="+",
        )
        self.header_canvas.bind(
            "<Configure>",
            self._schedule_header_resize,
            add="+",
        )
        self.root.bind("<Configure>", self._schedule_header_resize, add="+")
        self._bind_canvas_wheel(self.header_content, self.header_canvas)
        self._schedule_header_resize()
        self.root.after_idle(self._set_initial_pane_sash)

    def _set_initial_pane_sash(self) -> None:
        """Give the editor enough initial width without locking the user's sash."""

        if self._initial_sash_set or not hasattr(self, "main_pane"):
            return
        self.root.update_idletasks()
        width = self.main_pane.winfo_width()
        if width <= 1:
            self.root.after(30, self._set_initial_pane_sash)
            return
        try:
            self.main_pane.sashpos(0, int(width * INITIAL_LIST_PANE_RATIO))
        except tk.TclError:
            return
        self._initial_sash_set = True

    def _toggle_source_details(self) -> None:
        self._source_details_visible = not self._source_details_visible
        if self._source_details_visible:
            self.source_advanced.grid()
            self.source_details_button.configure(text="詳細設定を隠す")
        else:
            self.source_advanced.grid_remove()
            self.source_details_button.configure(text="詳細設定を表示")
        self._schedule_header_resize()

    def _toggle_log(self) -> None:
        self._log_visible = not self._log_visible
        if self._log_visible:
            self.log_frame.grid()
            self.log_toggle_button.configure(text="ログを隠す")
        else:
            self.log_frame.grid_remove()
            self.log_toggle_button.configure(text="ログを表示")
        self._schedule_header_resize()

    def _schedule_header_resize(self, event: tk.Event[Any] | None = None) -> None:
        """Coalesce responsive header sizing after wrapping/theme changes."""

        if event is not None and event.widget not in {
            self.root,
            self.header_canvas,
            self.header_content,
        }:
            return
        if self._header_resize_after_id is not None:
            return
        try:
            self._header_resize_after_id = self.root.after_idle(
                self._resize_header_for_viewport
            )
        except tk.TclError:
            self._header_resize_after_id = None

    def _resize_header_for_viewport(self) -> None:
        """Give the editor a usable body and scroll an oversized header.

        At 150-200% Windows text scaling, the complete server/status header can
        legitimately need more vertical space than a 720p window provides.
        It is kept intact in a scroll region instead of letting Tk reduce the
        editor pane (and its buttons) to one pixel.
        """

        self._header_resize_after_id = None
        try:
            outer_height = max(1, self.outer_frame.winfo_height())
            requested_height = max(1, self.header_content.winfo_reqheight())
            log_height = (
                self.log_frame.winfo_reqheight() + 7
                if self.log_frame.winfo_ismapped()
                else 0
            )
            main_reserve = max(180, min(360, int(outer_height * 0.45)))
            available = max(96, outer_height - main_reserve - log_height)
            # Avoid showing a scrollbar merely because wrapping leaves the
            # final status line slightly taller than the budget.  Borrow only
            # the space above a 260px editor floor; larger headers still scroll.
            borrowable = max(0, main_reserve - 260)
            target_height = (
                requested_height
                if requested_height <= available + borrowable
                else available
            )
            current_height = int(float(self.header_canvas.cget("height")))
            if current_height != target_height:
                self.header_canvas.configure(height=target_height)

            canvas_width = max(1, self.header_canvas.winfo_width())
            self.header_canvas.itemconfigure(
                self._header_window,
                width=canvas_width,
            )
            content_height = max(
                requested_height,
                self.header_content.winfo_height(),
            )
            self.header_canvas.configure(
                scrollregion=(0, 0, canvas_width, content_height)
            )
            if requested_height > target_height + 1:
                self.header_scrollbar.grid()
            else:
                self.header_scrollbar.grid_remove()
                self.header_canvas.yview_moveto(0.0)
        except tk.TclError:
            return

    @staticmethod
    def _bind_canvas_wheel(widget: tk.Misc, canvas: tk.Canvas) -> None:
        """Route the mouse wheel to a detail tab even above child inputs."""

        if getattr(widget, "_uid_editor_own_scroll", False):
            return

        def wheel(event: tk.Event[Any]) -> str | None:
            if event.delta:
                canvas.yview_scroll(int(-event.delta / 120), "units")
                return "break"
            return None

        widget.bind("<MouseWheel>", wheel, add="+")
        for child in widget.winfo_children():
            UIDPalEditorApp._bind_canvas_wheel(child, canvas)

    @staticmethod
    def _bind_label_wrap(
        label: ttk.Label,
        *,
        minimum: int = 140,
        inset: int = 4,
    ) -> None:
        """Keep localized label text inside its allocated width.

        A fixed ``wraplength`` is measured in pixels and therefore becomes
        incorrect when the window, split pane, Windows text scale, or display
        DPI changes.  Tracking the actual label width avoids both clipped text
        and an oversized invisible request that can squeeze neighbouring
        buttons down to a few pixels.
        """

        def resize(event: tk.Event[Any]) -> None:
            allocated = max(1, int(event.width))
            wrap = (
                max(1, int(minimum))
                if allocated <= 1
                else max(1, allocated - int(inset))
            )
            try:
                current = int(float(label.cget("wraplength") or 0))
            except (TypeError, ValueError, tk.TclError):
                current = 0
            if current != wrap:
                try:
                    label.configure(wraplength=wrap)
                except tk.TclError:
                    pass

        label.bind("<Configure>", resize, add="+")

    @staticmethod
    def _clamp_toplevel_to_screen(window: tk.Toplevel) -> None:
        """Keep the mapped client rectangle inside the current display."""

        for _attempt in range(2):
            window.update_idletasks()
            screen_width = max(1, window.winfo_screenwidth())
            screen_height = max(1, window.winfo_screenheight())
            root_x = window.winfo_rootx()
            root_y = window.winfo_rooty()
            shift_x = 0
            shift_y = 0
            if root_x < 0:
                shift_x = -root_x
            elif root_x + window.winfo_width() > screen_width:
                shift_x = screen_width - (root_x + window.winfo_width())
            if root_y < 0:
                shift_y = -root_y
            elif root_y + window.winfo_height() > screen_height:
                shift_y = screen_height - (root_y + window.winfo_height())
            if not shift_x and not shift_y:
                return
            window.geometry(
                f"+{window.winfo_x() + shift_x}+{window.winfo_y() + shift_y}"
            )

    def _build_detail_panel(self, parent: ttk.Frame) -> None:
        host = parent
        host.rowconfigure(0, weight=1)
        host.columnconfigure(0, weight=1)
        self.detail_outer_canvas = tk.Canvas(
            host,
            highlightthickness=0,
            borderwidth=0,
        )
        self.detail_outer_canvas.grid(row=0, column=0, sticky="nsew")
        detail_outer_scroll = ttk.Scrollbar(
            host,
            orient=tk.VERTICAL,
            command=self.detail_outer_canvas.yview,
        )
        detail_outer_scroll.grid(row=0, column=1, sticky="ns")
        detail_outer_horizontal = ttk.Scrollbar(
            host,
            orient=tk.HORIZONTAL,
            command=self.detail_outer_canvas.xview,
        )
        detail_outer_horizontal.grid(row=1, column=0, sticky="ew")
        self.detail_outer_canvas.configure(
            yscrollcommand=detail_outer_scroll.set,
            xscrollcommand=detail_outer_horizontal.set,
        )
        detail_content = ttk.Frame(self.detail_outer_canvas)
        detail_window = self.detail_outer_canvas.create_window(
            (0, 0),
            window=detail_content,
            anchor="nw",
        )

        detail_sync_after_id: str | None = None

        def sync_detail_viewport() -> None:
            nonlocal detail_sync_after_id
            detail_sync_after_id = None
            try:
                viewport_width = max(1, self.detail_outer_canvas.winfo_width())
                try:
                    controls_width = edit_actions.winfo_reqwidth()
                    portrait_width = self.pal_portrait_label.winfo_reqwidth() + 12
                except (NameError, tk.TclError):
                    controls_width = 240
                    portrait_width = 76
                # The form tabs own their horizontal scrollbar.  Let hero and
                # footer labels wrap to the visible viewport under normal
                # widths; only preserve a wider outer surface when an extreme
                # sash position cannot fit the unwrappable action buttons.
                minimum_width = max(
                    320,
                    controls_width + portrait_width + 30,
                )
                width = max(viewport_width, minimum_width)
                height = max(
                    self.detail_outer_canvas.winfo_height(),
                    detail_content.winfo_reqheight(),
                )
                self.detail_outer_canvas.itemconfigure(
                    detail_window,
                    width=width,
                    height=height,
                )
                self.detail_outer_canvas.configure(
                    scrollregion=(0, 0, width, height)
                )
            except tk.TclError:
                return

        def schedule_detail_sync(_event: tk.Event[Any] | None = None) -> None:
            nonlocal detail_sync_after_id
            if detail_sync_after_id is not None:
                return
            try:
                detail_sync_after_id = self.root.after_idle(sync_detail_viewport)
            except tk.TclError:
                detail_sync_after_id = None

        detail_content.bind("<Configure>", schedule_detail_sync, add="+")
        self.detail_outer_canvas.bind(
            "<Configure>",
            schedule_detail_sync,
            add="+",
        )
        parent = detail_content
        parent.rowconfigure(1, weight=1, minsize=260)
        parent.columnconfigure(0, weight=1)

        self.hero_card = RoundedCard(
            parent,
            radius=14,
            inset=5,
            padding=10,
        )
        self.hero_card.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        hero = self.hero_card.body
        hero.columnconfigure(1, weight=1)
        self.pal_portrait_label = ttk.Label(
            hero,
            text="画像なし",
            anchor=tk.CENTER,
            style="Portrait.TLabel",
        )
        self.pal_portrait_label.grid(
            row=0, column=0, rowspan=5, sticky="nw", padx=(0, 12)
        )
        self.pal_title_label = ttk.Label(
            hero,
            textvariable=self.pal_title_var,
            style="PalTitle.TLabel",
            justify=tk.LEFT,
            wraplength=300,
        )
        self.pal_title_label.grid(row=0, column=1, sticky="sew")
        self.pal_id_label = ttk.Label(
            hero,
            textvariable=self.pal_id_var,
            style="PalId.TLabel",
            justify=tk.LEFT,
            wraplength=300,
        )
        self.pal_id_label.grid(row=1, column=1, sticky="new", pady=(1, 0))
        self.pal_summary_label = ttk.Label(
            hero,
            textvariable=self.pal_summary_var,
            style="PalSummary.TLabel",
            wraplength=300,
        )
        self.pal_summary_label.grid(row=2, column=1, sticky="ew", pady=(5, 0))
        self.mode_label = ttk.Label(
            hero,
            textvariable=self.mode_var,
            style="HeroWarning.TLabel",
            wraplength=300,
        )
        self.mode_label.grid(row=3, column=1, sticky="ew", pady=(7, 0))
        for hero_label in (
            self.pal_title_label,
            self.pal_id_label,
            self.pal_summary_label,
            self.mode_label,
        ):
            self._bind_label_wrap(hero_label, minimum=96)
        edit_actions = ttk.Frame(hero, style="Card.TFrame")
        edit_actions.grid(row=4, column=1, sticky="w", pady=(8, 0))
        self.apply_button = ttk.Button(
            edit_actions,
            text="編集内容を適用",
            command=self._apply_current,
        )
        self.apply_button.grid(row=0, column=0, sticky="w")
        self.duplicate_button = ttk.Button(
            edit_actions,
            text="パルを複製",
            command=self._duplicate_current,
        )
        self.duplicate_button.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.character_change_button = ttk.Button(
            edit_actions,
            text="パルの種類を変更…",
            command=self._open_pal_picker,
        )
        self.character_change_button.grid(
            row=1,
            column=0,
            columnspan=2,
            sticky="w",
            pady=(6, 0),
        )

        self.detail_notebook = ttk.Notebook(parent)
        self.detail_notebook.grid(row=1, column=0, sticky="nsew")

        tab_contents: dict[str, ttk.Frame] = {}
        tab_rows: dict[str, int] = {}
        tab_canvases: list[tk.Canvas] = []
        for key, title in (
            ("basic", "基本"),
            ("skills", "スキル"),
            ("enhancement", "個体値・強化"),
            ("details", "作業・詳細"),
        ):
            shell = ttk.Frame(self.detail_notebook)
            shell.rowconfigure(0, weight=1)
            shell.columnconfigure(0, weight=1)
            self.detail_notebook.add(shell, text=title)
            canvas = tk.Canvas(shell, highlightthickness=0, borderwidth=0)
            scrollbar = ttk.Scrollbar(shell, orient=tk.VERTICAL, command=canvas.yview)
            horizontal = ttk.Scrollbar(shell, orient=tk.HORIZONTAL, command=canvas.xview)
            canvas.configure(
                yscrollcommand=scrollbar.set,
                xscrollcommand=horizontal.set,
            )
            canvas.grid(row=0, column=0, sticky="nsew")
            scrollbar.grid(row=0, column=1, sticky="ns")
            horizontal.grid(row=1, column=0, sticky="ew")
            content = ttk.Frame(canvas, padding=(9, 7, 10, 12))
            content.columnconfigure(0, minsize=DETAIL_LABEL_MIN_WIDTH)
            content.columnconfigure(1, weight=1, minsize=DETAIL_VALUE_MIN_WIDTH)
            window = canvas.create_window((0, 0), window=content, anchor="nw")

            def update_scroll_region(
                _event: tk.Event[Any] | None = None,
                *,
                current_canvas: tk.Canvas = canvas,
            ) -> None:
                current_canvas.configure(scrollregion=current_canvas.bbox("all"))

            def fit_width(
                event: tk.Event[Any],
                *,
                current_canvas: tk.Canvas = canvas,
                current_window: int = window,
            ) -> None:
                current_canvas.itemconfigure(
                    current_window,
                    width=max(event.width, DETAIL_FORM_MIN_WIDTH),
                )

            content.bind("<Configure>", update_scroll_region)
            canvas.bind("<Configure>", fit_width)
            tab_contents[key] = content
            tab_rows[key] = 0
            tab_canvases.append(canvas)

        self.detail_canvas = tab_canvases[0]

        section_tabs = {
            "基本情報・ステータス": "basic",
            "スキル・技（名前から選択）": "skills",
            "Palworld 1.0 追加特性": "enhancement",
            "個体値・ランク": "enhancement",
            "作業適性": "details",
        }
        initial_numeric_config = ToolConfig()
        for section, definitions in FIELD_SECTIONS:
            tab_key = section_tabs[section]
            detail = tab_contents[tab_key]
            row = tab_rows[tab_key]
            if tab_key == "skills":
                skill_help_label = ttk.Label(
                    detail,
                    text=(
                        "表示名またはIDで検索できます。候補が1件なら追加またはEnterで反映し、"
                        "満枠時は既存行を選んで入れ替えてください。"
                        "装備技へ新しく追加した技は、習得済みにも安全に登録されます。"
                    ),
                    style="Readonly.TLabel",
                    justify=tk.LEFT,
                    wraplength=520,
                )
                skill_help_label.grid(
                    row=row,
                    column=0,
                    columnspan=2,
                    sticky="ew",
                    pady=(1, 7),
                )
                self._bind_label_wrap(skill_help_label, minimum=180)
                row += 1
                skill_notebook = ttk.Notebook(detail)
                skill_notebook.grid(
                    row=row,
                    column=0,
                    columnspan=2,
                    sticky="nsew",
                    pady=(0, 4),
                )
                detail.rowconfigure(row, weight=1)
                skill_tabs = {
                    "passive_skills": ("パッシブ（4枠）", 4),
                    "active_skills": ("装備技（3枠）", 3),
                    "mastered_skills": ("習得済み（技を覚えさせる）", None),
                }
                for field, _label, _kind, _raw_keys in definitions:
                    title, maximum = skill_tabs[field]
                    page = ttk.Frame(skill_notebook, padding=(7, 6))
                    page.rowconfigure(0, weight=1)
                    page.columnconfigure(0, weight=1)
                    skill_notebook.add(page, text=title)
                    picker = SkillMultiPicker(
                        page,
                        field=field,
                        max_items=maximum,
                    )
                    picker.grid(row=0, column=0, sticky="nsew")
                    self.skill_editors[field] = picker
                    self.field_widgets[field] = picker
                tab_rows[tab_key] = row + 1
                continue
            if row:
                ttk.Separator(detail).grid(
                    row=row, column=0, columnspan=2, sticky="ew", pady=(9, 4)
                )
                row += 1
            ttk.Label(detail, text=section, style="Section.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(1, 6)
            )
            row += 1
            for field, label, kind, _raw_keys in definitions:
                field_label_text = (
                    f"{label}（一覧を開く）" if field == "character_id" else label
                )
                field_label = ttk.Label(
                    detail,
                    text=field_label_text,
                    justify=tk.LEFT,
                    wraplength=DETAIL_LABEL_MIN_WIDTH - 12,
                )
                field_label.grid(
                    row=row,
                    column=0,
                    sticky="new",
                    padx=(0, 10),
                    pady=3,
                )
                self._bind_label_wrap(field_label, minimum=96, inset=10)
                if field == "work_suitability":
                    widget = WorkSuitabilityEditor(detail)
                    widget.grid(row=row, column=1, sticky="nsew", pady=3)
                    self.work_suitability_editor = widget
                    self.field_widgets[field] = widget
                elif kind in {"list", "json"}:
                    height = 5 if kind == "list" else 7
                    text_shell = ttk.Frame(detail)
                    text_shell.grid(row=row, column=1, sticky="nsew", pady=3)
                    text_shell.rowconfigure(0, weight=1)
                    text_shell.columnconfigure(0, weight=1)
                    widget = tk.Text(
                        text_shell,
                        height=height,
                        width=1,
                        wrap="word",
                        undo=True,
                    )
                    widget._uid_editor_own_scroll = True  # type: ignore[attr-defined]
                    widget.grid(row=0, column=0, sticky="nsew")
                    text_scroll = ttk.Scrollbar(
                        text_shell,
                        orient=tk.VERTICAL,
                        command=widget.yview,
                    )
                    text_scroll.grid(row=0, column=1, sticky="ns")
                    widget.configure(yscrollcommand=text_scroll.set)
                    self.field_texts[field] = widget
                    self.field_widgets[field] = widget
                elif kind in {"int", "number"}:
                    bounds = _numeric_bounds_for(field, initial_numeric_config)
                    widget = BoundedNumericEditor(
                        detail,
                        minimum=bounds.minimum,
                        maximum=bounds.maximum,
                        integer=bounds.integer,
                        resolution=bounds.resolution,
                    )
                    widget.grid(row=row, column=1, sticky="ew", pady=3)
                    self.numeric_editors[field] = widget
                    self.field_widgets[field] = widget
                else:
                    variable = tk.StringVar()
                    self.field_vars[field] = variable
                    if field == "gender":
                        widget = ttk.Combobox(
                            detail,
                            textvariable=variable,
                            values=("オス", "メス"),
                            state="readonly",
                        )
                    elif field == "character_id":
                        widget = ttk.Entry(
                            detail,
                            textvariable=variable,
                            state="readonly",
                            cursor="hand2",
                        )
                        field_label.configure(cursor="hand2")
                        field_label.bind(
                            "<Button-1>", self._on_character_id_activate
                        )
                        widget.bind("<Button-1>", self._on_character_id_activate)
                        widget.bind("<Return>", self._on_character_id_activate)
                        widget.bind("<space>", self._on_character_id_activate)
                    elif kind == "bool":
                        widget = ttk.Combobox(
                            detail,
                            textvariable=variable,
                            values=("いいえ", "はい"),
                            state="readonly",
                        )
                    else:
                        widget = ttk.Entry(detail, textvariable=variable)
                    widget.grid(row=row, column=1, sticky="ew", pady=3)
                    self.field_widgets[field] = widget
                row += 1
            tab_rows[tab_key] = row

        self._bind_derived_preview_inputs()

        detail = tab_contents["details"]
        row = tab_rows["details"]
        ttk.Separator(detail).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=(9, 4)
        )
        row += 1
        ttk.Label(
            detail,
            text="所有権・セーブメタデータ（読取専用）",
            style="Section.TLabel",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 5))
        row += 1

        readonly_fields = (
            ("owner_uid", "所有者UID"),
            ("instance_id", "パルインスタンスID"),
            ("container_id", "コンテナID"),
            ("slot_index", "コンテナスロット"),
            ("owned_time", "捕獲日時 / 所有開始日時"),
            ("special_passives", "世界樹 / 突然変異パッシブ"),
            ("catalog_names", "カタログ名（パル / スキル）"),
            ("partner_skill", "パートナースキル（カタログ）"),
            ("elements", "属性（カタログ）"),
            ("base_work", "基礎作業適性（カタログ）"),
            ("added_work", "追加作業ランク（セーブ値・読取専用）"),
            ("passive_work", "パッシブによる作業ランク補正"),
            ("work_exact", "作業適性の確定可否 / 問題"),
            ("learnset", "レベル習得スキル（カタログ）"),
            ("derived_stats", "ゲーム計算ステータス（読取専用）"),
            ("location", "所在"),
            ("ownership", "所有権の一致判定"),
        )
        for field, label in readonly_fields:
            readonly_label = ttk.Label(
                detail,
                text=label,
                justify=tk.LEFT,
                wraplength=DETAIL_LABEL_MIN_WIDTH - 10,
            )
            readonly_label.grid(
                row=row,
                column=0,
                sticky="new",
                padx=(0, 8),
                pady=2,
            )
            self._bind_label_wrap(readonly_label, minimum=96, inset=10)
            variable = tk.StringVar()
            self.readonly_vars[field] = variable
            entry = ttk.Entry(detail, textvariable=variable, state="readonly")
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            row += 1

        raw_label = ttk.Label(
            detail,
            text="生のSaveParameter（読取専用）",
            justify=tk.LEFT,
            wraplength=DETAIL_LABEL_MIN_WIDTH - 10,
        )
        raw_label.grid(row=row, column=0, sticky="new", padx=(0, 8), pady=2)
        self._bind_label_wrap(raw_label, minimum=96, inset=10)
        raw_shell = ttk.Frame(detail)
        raw_shell.grid(row=row, column=1, sticky="nsew", pady=2)
        raw_shell.rowconfigure(0, weight=1)
        raw_shell.columnconfigure(0, weight=1)
        self.raw_text = tk.Text(
            raw_shell,
            height=13,
            width=1,
            wrap="none",
            state="disabled",
            font=("Yu Gothic UI", 8),
        )
        self.raw_text._uid_editor_own_scroll = True  # type: ignore[attr-defined]
        self.raw_text.grid(row=0, column=0, sticky="nsew")
        raw_y = ttk.Scrollbar(raw_shell, orient=tk.VERTICAL, command=self.raw_text.yview)
        raw_y.grid(row=0, column=1, sticky="ns")
        raw_x = ttk.Scrollbar(raw_shell, orient=tk.HORIZONTAL, command=self.raw_text.xview)
        raw_x.grid(row=1, column=0, sticky="ew")
        self.raw_text.configure(
            yscrollcommand=raw_y.set,
            xscrollcommand=raw_x.set,
        )

        for key, content in tab_contents.items():
            self._bind_canvas_wheel(content, tab_canvases[
                ("basic", "skills", "enhancement", "details").index(key)
            ])

        self.detail_footer_label = ttk.Label(
            parent,
            text="編集内容はまずメモリ上に適用されます。Level.savへの書き込みは［変更を保存］で実行します。",
            style="Readonly.TLabel",
            justify=tk.LEFT,
            wraplength=520,
        )
        self.detail_footer_label.grid(row=2, column=0, sticky="ew", pady=(5, 0))
        self._bind_label_wrap(self.detail_footer_label, minimum=180)
        self.hero_card.bind("<Configure>", schedule_detail_sync, add="+")
        self.detail_notebook.bind("<Configure>", schedule_detail_sync, add="+")
        self.detail_footer_label.bind(
            "<Configure>",
            schedule_detail_sync,
            add="+",
        )
        self._bind_canvas_wheel(self.hero_card, self.detail_outer_canvas)
        self._bind_canvas_wheel(self.detail_footer_label, self.detail_outer_canvas)
        schedule_detail_sync()

    def _apply_tk_palette(self, widget: tk.Misc, palette: ThemePalette) -> None:
        """Recolour non-ttk widgets, including dialogs created after startup."""

        try:
            if isinstance(widget, RoundedCard):
                widget.set_palette(
                    background=palette.background,
                    surface=palette.surface,
                    border=palette.border,
                )
            elif isinstance(widget, (tk.Tk, tk.Toplevel)):
                widget.configure(background=palette.background)
                if isinstance(widget, tk.Toplevel) and self._theme_state is not None:
                    apply_title_bar_theme(widget, self._theme_state)
            elif isinstance(widget, tk.Text):
                widget.configure(
                    background=palette.field_background,
                    foreground=palette.field_foreground,
                    insertbackground=palette.field_foreground,
                    selectbackground=palette.selection_background,
                    selectforeground=palette.selection_foreground,
                    highlightbackground=palette.border,
                    highlightcolor=palette.selection_background,
                )
            elif isinstance(widget, tk.Canvas):
                role = getattr(widget, "_uid_editor_background_role", "surface")
                widget.configure(
                    background=(
                        palette.background
                        if role == "background"
                        else palette.surface
                    )
                )
        except tk.TclError:
            # A widget may disappear while a periodic theme refresh is walking
            # a modal dialog.  Theme following must never interrupt save work.
            return
        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for child in children:
            self._apply_tk_palette(child, palette)

    def _apply_windows_theme(self, *, force: bool = False) -> None:
        state = detect_windows_theme()
        palette = build_palette(state)
        if (
            not force
            and state == self._theme_state
            and palette == self._theme_palette
        ):
            return
        theme_name = "vista" if state.mode == "light" else "clam"
        if theme_name in self.style.theme_names():
            self.style.theme_use(theme_name)

        self._theme_state = state
        self._theme_palette = palette
        self.root.option_add("*Text.background", palette.field_background)
        self.root.option_add("*Text.foreground", palette.field_foreground)
        self.root.option_add("*Text.insertBackground", palette.field_foreground)
        self.root.option_add("*Text.selectBackground", palette.selection_background)
        self.root.option_add("*Text.selectForeground", palette.selection_foreground)
        self.root.option_add("*Canvas.background", palette.surface)
        self.root.option_add("*Listbox.background", palette.field_background)
        self.root.option_add("*Listbox.foreground", palette.field_foreground)
        self.root.option_add("*Listbox.selectBackground", palette.selection_background)
        self.root.option_add("*Listbox.selectForeground", palette.selection_foreground)
        self.root.option_add("*TCombobox*Listbox.background", palette.field_background)
        self.root.option_add("*TCombobox*Listbox.foreground", palette.field_foreground)
        self.root.option_add(
            "*TCombobox*Listbox.selectBackground", palette.selection_background
        )
        self.root.option_add(
            "*TCombobox*Listbox.selectForeground", palette.selection_foreground
        )

        common = {
            "background": palette.background,
            "foreground": palette.foreground,
        }
        self.style.configure(
            ".",
            **common,
            troughcolor=palette.surface,
            bordercolor=palette.border,
            lightcolor=palette.border,
            darkcolor=palette.border,
            selectbackground=palette.selection_background,
            selectforeground=palette.selection_foreground,
        )
        self.style.configure("TFrame", background=palette.background)
        self.style.configure("Card.TFrame", background=palette.surface)
        self.style.configure("RoundedCard.TFrame", background=palette.surface)
        self.style.configure(
            "RoundedCard.TLabel",
            background=palette.surface,
            foreground=palette.foreground,
        )
        self.style.configure("RoundedCard.TNotebook", background=palette.surface)
        self.style.configure(
            "RoundedCard.TCheckbutton",
            background=palette.surface,
            foreground=palette.foreground,
        )
        self.style.map(
            "RoundedCard.TCheckbutton",
            background=[
                ("disabled", palette.surface),
                ("active", palette.surface),
                ("!disabled", palette.surface),
            ],
            foreground=[("disabled", palette.disabled_foreground)],
        )
        self.style.configure(
            "RoundedCardTitle.TLabel",
            background=palette.surface,
            foreground=palette.foreground,
            font=("Yu Gothic UI", 10, "bold"),
        )
        self.style.configure("TLabelframe", background=palette.background)
        self.style.configure(
            "TLabelframe.Label",
            background=palette.background,
            foreground=palette.foreground,
        )
        self.style.configure("TLabel", **common)
        self.style.configure(
            "Portrait.TLabel",
            background=palette.surface,
            foreground=palette.muted_foreground,
            anchor=tk.CENTER,
        )
        self.style.configure(
            "PalTitle.TLabel",
            background=palette.surface,
            foreground=palette.foreground,
            font=("Yu Gothic UI", 17, "bold"),
        )
        self.style.configure(
            "PalId.TLabel",
            background=palette.surface,
            foreground=palette.muted_foreground,
            font=("Yu Gothic UI", 9),
        )
        self.style.configure(
            "PalSummary.TLabel",
            background=palette.surface,
            foreground=palette.foreground,
            font=("Yu Gothic UI", 10),
        )
        self.style.configure(
            "HeroWarning.TLabel",
            background=palette.surface,
            foreground=palette.warning_foreground,
        )
        self.style.configure(
            "Section.TLabel",
            foreground=palette.foreground,
            font=("Yu Gothic UI", 10, "bold"),
        )
        self.style.configure(
            "Heading.TLabel",
            foreground=palette.foreground,
            font=("Yu Gothic UI", 15, "bold"),
        )
        self.style.configure(
            "NumericRange.TLabel",
            foreground=palette.muted_foreground,
            font=("Yu Gothic UI", 8),
        )
        self.style.configure(
            "TButton",
            background=palette.button_background,
            foreground=palette.foreground,
            bordercolor=palette.border,
            padding=(10, 6),
        )
        self.style.map(
            "TButton",
            background=[("active", palette.button_active_background)],
            foreground=[
                ("disabled", palette.disabled_foreground),
                ("active", palette.button_active_foreground),
            ],
        )
        self.style.configure(
            "TEntry",
            fieldbackground=palette.field_background,
            foreground=palette.field_foreground,
            insertcolor=palette.field_foreground,
            bordercolor=palette.border,
        )
        self.style.map(
            "TEntry",
            fieldbackground=[("readonly", palette.surface), ("disabled", palette.surface)],
            foreground=[("disabled", palette.disabled_foreground)],
        )
        self.style.configure(
            "TCombobox",
            fieldbackground=palette.field_background,
            background=palette.button_background,
            foreground=palette.field_foreground,
            arrowcolor=palette.field_foreground,
            bordercolor=palette.border,
        )
        self.style.map(
            "TCombobox",
            fieldbackground=[
                ("disabled", palette.surface),
                ("readonly", palette.field_background),
            ],
            background=[
                ("disabled", palette.surface),
                ("pressed", palette.button_active_background),
                ("active", palette.button_active_background),
            ],
            arrowcolor=[
                ("disabled", palette.disabled_foreground),
                ("pressed", palette.button_active_foreground),
                ("active", palette.button_active_foreground),
            ],
            selectbackground=[("readonly", palette.selection_background)],
            selectforeground=[("readonly", palette.selection_foreground)],
            foreground=[("disabled", palette.disabled_foreground)],
        )
        self.style.configure(
            "Treeview",
            rowheight=72,
            background=palette.field_background,
            fieldbackground=palette.field_background,
            foreground=palette.field_foreground,
            bordercolor=palette.border,
        )
        self.style.map(
            "Treeview",
            background=[("selected", palette.selection_background)],
            foreground=[
                ("disabled", palette.disabled_foreground),
                ("selected", palette.selection_foreground),
            ],
        )
        self.style.configure(
            "Treeview.Heading",
            background=palette.button_background,
            foreground=palette.foreground,
        )
        self.style.map(
            "Treeview.Heading",
            background=[
                ("pressed", palette.button_active_background),
                ("active", palette.button_active_background),
            ],
            foreground=[
                ("pressed", palette.button_active_foreground),
                ("active", palette.button_active_foreground),
            ],
        )
        self.style.configure(
            "TNotebook",
            background=palette.background,
            bordercolor=palette.border,
        )
        self.style.configure(
            "TNotebook.Tab",
            background=palette.button_background,
            foreground=palette.foreground,
            padding=(10, 6),
        )
        self.style.map(
            "TNotebook.Tab",
            background=[
                ("selected", palette.field_background),
                ("active", palette.button_active_background),
            ],
            foreground=[
                ("selected", palette.field_foreground),
                ("active", palette.button_active_foreground),
            ],
        )
        self.style.configure(
            "RoundedCard.TNotebook.Tab",
            background=palette.button_background,
            foreground=palette.foreground,
            padding=(10, 6),
        )
        self.style.map(
            "RoundedCard.TNotebook.Tab",
            background=[
                ("selected", palette.field_background),
                ("active", palette.button_active_background),
            ],
            foreground=[
                ("selected", palette.field_foreground),
                ("active", palette.button_active_foreground),
            ],
        )
        self.style.configure("Readonly.TLabel", foreground=palette.readonly_foreground)
        self.style.configure("Warning.TLabel", foreground=palette.warning_foreground)
        self.style.configure(
            "TScrollbar",
            background=palette.button_background,
            troughcolor=palette.surface,
            arrowcolor=palette.foreground,
            bordercolor=palette.border,
            lightcolor=palette.border,
            darkcolor=palette.border,
        )
        self.style.map(
            "TScrollbar",
            background=[("active", palette.button_active_background)],
            arrowcolor=[("active", palette.button_active_foreground)],
        )
        self.style.configure(
            "TScale",
            background=palette.surface,
            troughcolor=palette.field_background,
            bordercolor=palette.border,
            lightcolor=palette.selection_background,
            darkcolor=palette.selection_background,
        )
        self.style.map(
            "TScale",
            background=[
                ("disabled", palette.border),
                ("active", palette.button_active_background),
            ],
            troughcolor=[("disabled", palette.surface)],
            lightcolor=[("disabled", palette.border)],
            darkcolor=[("disabled", palette.border)],
        )
        self.style.configure(
            "TPanedwindow",
            background=palette.border,
            bordercolor=palette.border,
        )
        self.style.configure("TSeparator", background=palette.border)
        self.tree.tag_configure(
            "readonly",
            foreground=palette.readonly_foreground,
        )
        self.tree.tag_configure(
            "draft",
            background=palette.draft_background,
            foreground=palette.draft_foreground,
        )
        self._apply_tk_palette(self.root, palette)
        dialog = self._pal_picker_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.apply_palette(
                        palette,
                        theme_applier=self._apply_tk_palette,
                    )
                else:
                    self._pal_picker_dialog = None
            except tk.TclError:
                self._pal_picker_dialog = None
        apply_title_bar_theme(self.root, state)
        if hasattr(self, "log_text"):
            mode_name = {
                "light": "ライト",
                "dark": "ダーク",
                "high_contrast": "ハイコントラスト",
            }.get(state.mode, state.mode)
            self._log(f"Windowsカラーテーマ: {mode_name}")

    def _poll_windows_theme(self) -> None:
        self._theme_after_id = None
        try:
            self._apply_windows_theme()
        except tk.TclError:
            # A transient theme engine error must not produce an endless Tk
            # callback traceback while the application remains usable.
            pass
        finally:
            try:
                self._theme_after_id = self.root.after(2000, self._poll_windows_theme)
            except tk.TclError:
                self._theme_after_id = None

    def _on_root_focus(self, _event: tk.Event[Any]) -> None:
        self._apply_windows_theme()

    @staticmethod
    def _world_level_path(world: WorldInfo) -> Path:
        return Path(getattr(world, "level_path")).expanduser().resolve()

    @classmethod
    def _world_folder(cls, world: WorldInfo) -> Path:
        folder = getattr(world, "save_folder", None) or getattr(world, "world_folder", None)
        return Path(folder).expanduser().resolve() if folder else cls._world_level_path(world).parent

    @classmethod
    def _world_display_label(cls, world: WorldInfo) -> str:
        label = getattr(world, "display_label", None)
        if callable(label):
            label = label()
        if label:
            return str(label)
        name = getattr(world, "name", None) or getattr(world, "world_name", None)
        world_id = getattr(world, "world_id", None) or cls._world_folder(world).name
        return f"{name} — {world_id}" if name else str(world_id)

    @staticmethod
    def _player_uid(player: PlayerInfo) -> str:
        return normalize_uid(getattr(player, "uid"))

    @classmethod
    def _player_display_label(cls, player: PlayerInfo) -> str:
        uid = cls._player_uid(player)
        name = getattr(player, "name", None) or "不明なユーザー"
        level = getattr(player, "level", None)
        platform = getattr(player, "platform", None)
        guild = getattr(player, "guild_name", None)
        pieces = [name]
        if level is not None:
            pieces.append(f"Lv.{level}")
        if platform:
            pieces.append(str(platform))
        if guild:
            pieces.append(str(guild))
        pieces.append(f"UID{uid[:8]}…")
        return " — ".join(pieces)

    @classmethod
    def _player_information_text(cls, player: PlayerInfo) -> str:
        uid = cls._player_uid(player)
        name = getattr(player, "name", None) or "不明なユーザー"
        level = getattr(player, "level", None)
        identity_loaded = getattr(player, "player_save_uid_matches", None) is not None
        missing_text = (
            "セーブ内に記録なし" if identity_loaded else "未確認（ユーザー情報を読み込んでください）"
        )
        platform = getattr(player, "platform", None) or missing_text
        steam_id = getattr(player, "steam_id64", None) or missing_text
        account_id = getattr(player, "account_id", None)
        account_type = getattr(player, "account_id_type", None)
        parts = [
            f"名前: {name}",
            f"レベル: {level if level is not None else '不明'}",
            f"プラットフォーム: {platform}",
            f"SteamID64: {steam_id}",
        ]
        if account_id:
            label = {
                "PsnAccountId": "PSNアカウントID",
                "PlatformAccountId": "プラットフォームアカウントID",
                "EOSProductUserId": "EOSユーザーID",
            }.get(str(account_type), "アカウントID")
            parts.append(f"{label}: {account_id}")
        guild = getattr(player, "guild_name", None)
        if guild:
            parts.append(f"ギルド: {guild}")
        parts.append(f"プレイヤーUID: UID{uid}")
        warnings = tuple(getattr(player, "identity_warnings", ()) or ())
        if warnings:
            parts.append(f"注意: {warnings[0]}")
        return "  |  ".join(parts)

    def _selected_world(self) -> WorldInfo | None:
        return self._worlds_by_label.get(self.world_var.get())

    def _selected_level_path(self) -> Path | None:
        value = self.save_var.get().strip()
        if not value:
            return None
        try:
            return resolve_level_path(value)
        except (FileNotFoundError, NotADirectoryError, ValueError, OSError):
            return None

    def _selection_matches_session(self) -> bool:
        if self.session is None:
            return False
        level_path = self._selected_level_path()
        if level_path is None:
            return False
        try:
            uid = normalize_uid(self.uid_var.get())
            same_level = level_path.resolve() == self.session.level_path.resolve()
        except (TypeError, ValueError, OSError):
            return False
        return same_level and uid == self.session.target_uid

    def _can_load_selection(self) -> bool:
        if self._selected_level_path() is None:
            return False
        try:
            normalize_uid(self.uid_var.get())
        except (TypeError, ValueError):
            return False
        return True

    def _on_source_variable_changed(self, *_args: Any) -> None:
        if self._suppress_source_events:
            return
        matches = self._selection_matches_session()
        self._set_session_actions(matches)
        if hasattr(self, "load_button"):
            self.load_button.configure(
                state="normal" if not self._busy and self._can_load_selection() else "disabled"
            )
        if self.session is not None and not matches and not self._busy:
            suffix = (
                " 未保存の編集内容は、現在読み込み済みのセッションに保持されています。"
                if self._drafts
                else ""
            )
            self.status_var.set(
                "選択内容が変更されました。編集または保存する前に"
                "［セーブを読み込む］をクリックしてください。" + suffix
            )

    def _browse_server_root(self) -> None:
        current_text = self.server_var.get().strip()
        initial = Path(current_text).expanduser() if current_text else Path.cwd()
        if not initial.is_dir():
            initial = Path.cwd()
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="PalServerフォルダー（またはSaveGamesフォルダー）を選択",
            initialdir=str(initial),
            mustexist=True,
        )
        if chosen:
            self.server_var.set(chosen)
            self._refresh_worlds()

    def _refresh_worlds(
        self,
        _event: tk.Event[Any] | None = None,
        *,
        preferred_level: Path | None = None,
        quiet: bool = False,
    ) -> None:
        search_text = self.server_var.get().strip()
        search_path: Path | None = Path(search_text).expanduser() if search_text else None
        if search_path is None and preferred_level is not None:
            search_path = preferred_level
        if search_path is None and self.save_var.get().strip():
            search_path = Path(self.save_var.get().strip()).expanduser()
        if search_path is None:
            search_path = Path.cwd()

        try:
            worlds = discover_worlds(search_path)
            if not worlds and preferred_level is not None and search_path != preferred_level:
                worlds = discover_worlds(preferred_level)
        except Exception as exc:
            self._worlds_by_label.clear()
            self.world_combo.configure(values=())
            self.world_var.set("")
            if not quiet:
                self._show_exception("ワールドを検索できませんでした", exc)
            return

        mapping: dict[str, WorldInfo] = {}
        for index, world in enumerate(worlds, 1):
            base = self._world_display_label(world)
            label = base if base not in mapping else f"{base} [{index}]"
            mapping[label] = world
        self._worlds_by_label = mapping
        self.world_combo.configure(values=tuple(mapping))
        self.world_combo.configure(state="readonly" if mapping else "disabled")

        wanted: Path | None = None
        candidate = preferred_level or self._selected_level_path()
        if candidate is not None:
            try:
                wanted = resolve_level_path(candidate)
            except (FileNotFoundError, NotADirectoryError, ValueError, OSError):
                wanted = None
        selected_label = next(
            (
                label
                for label, world in mapping.items()
                if wanted is not None and self._world_level_path(world) == wanted.resolve()
            ),
            next(iter(mapping), ""),
        )
        self.world_var.set(selected_label)
        if selected_label:
            selected_world = mapping[selected_label]
            root = find_palserver_root(self._world_level_path(selected_world))
            if root is not None:
                self.server_var.set(str(root))
            self._on_world_selected()
            self._log(f"サーバーワールドを{len(mapping)}件検出しました")
        else:
            self._players_by_label.clear()
            self.player_combo.configure(values=())
            self.player_combo.configure(state="disabled")
            self.player_var.set("")
            if not quiet:
                messagebox.showwarning(
                    "ワールドが見つかりません",
                    "有効なSaveGames/<profile>/<world>/Level.savが見つかりません。"
                    "自動生成されたtool_backupsフォルダーは検索対象外です。",
                    parent=self.root,
                )

    def _populate_player_selector(
        self,
        players: list[PlayerInfo] | tuple[PlayerInfo, ...],
        *,
        preferred_uid: str | None = None,
        clear_uid_when_empty: bool = False,
        select_first: bool = True,
    ) -> None:
        mapping: dict[str, PlayerInfo] = {}
        for index, player in enumerate(players, 1):
            base = self._player_display_label(player)
            label = base if base not in mapping else f"{base} [{index}]"
            mapping[label] = player
        self._players_by_label = mapping
        self.player_combo.configure(values=tuple(mapping))
        self.player_combo.configure(state="readonly" if mapping else "disabled")
        normalized_preferred: str | None
        try:
            normalized_preferred = normalize_uid(preferred_uid) if preferred_uid else None
        except (TypeError, ValueError):
            normalized_preferred = None
        selected = next(
            (
                label
                for label, player in mapping.items()
                if normalized_preferred is not None
                and self._player_uid(player) == normalized_preferred
            ),
            next(iter(mapping), "") if select_first else "",
        )
        self.player_var.set(selected)
        if selected:
            self._on_player_selected()
        else:
            self.selected_user_info_var.set("ユーザーが見つかりません。")
            if clear_uid_when_empty:
                self.uid_var.set("")
                self._on_source_variable_changed()

    def _on_world_selected(self, _event: tk.Event[Any] | None = None) -> None:
        world = self._selected_world()
        if world is None:
            return
        level_path = self._world_level_path(world)
        current_uid = self.uid_var.get().strip()
        self._suppress_source_events = True
        try:
            self.save_var.set(str(level_path))
        finally:
            self._suppress_source_events = False
        try:
            players = discover_players(None, self._world_folder(world))
        except Exception as exc:
            players = []
            self._log(f"プレイヤーファイル検出警告: {exc}")
        self._populate_player_selector(
            players,
            preferred_uid=current_uid,
            clear_uid_when_empty=True,
        )
        self._on_source_variable_changed()
        self.status_var.set(
            f"ワールドを選択しました。プレイヤーセーブを{len(players)}件検出しました。"
            "［ユーザー情報を読み込む］またはユーザーを選択してから、"
            "［セーブを読み込む］をクリックしてください。"
        )

    def _on_player_selected(self, _event: tk.Event[Any] | None = None) -> None:
        player = self._players_by_label.get(self.player_var.get())
        if player is None:
            self.selected_user_info_var.set("ユーザーを選択してください。")
            return
        self.selected_user_info_var.set(self._player_information_text(player))
        self.uid_var.set(f"UID{self._player_uid(player)}")
        self._on_source_variable_changed()

    def _read_player_names(self) -> None:
        level_path = self._selected_level_path()
        if level_path is None:
            messagebox.showwarning(
                "ワールドを選択してください",
                "先にサーバーワールドまたは有効なLevel.savを選択してください。",
                parent=self.root,
            )
            return
        preferred_uid = self.uid_var.get().strip()
        self._set_busy(True, "ユーザー情報を読み込む前にバックアップを作成しています…")
        try:
            backup = create_backup(level_path)
            self._log(f"ユーザー情報読み込み用バックアップ: {backup}")
            self.status_var.set("バックアップからユーザー情報を読み込んでいます…")
            backup_level = backup / "Level.sav"
            decoded = decode_save(backup_level)
            self._log(
                f"ユーザー検索用に{decoded.save_format}を展開しました: "
                f"{decoded.compressed_size:,} → {decoded.decompressed_size:,}バイト"
            )
            players = [
                player
                for player in discover_players(decoded, backup)
                if not player.missing_player_save
            ]
            players = enrich_players_from_backup(players, backup, decode_save)
            self._populate_player_selector(
                players,
                preferred_uid=preferred_uid,
                clear_uid_when_empty=True,
            )
            self.status_var.set(
                f"ユーザーを{len(players)}件検出しました。ユーザーを選択して"
                "［セーブを読み込む］をクリックしてください。"
            )
            self._log(f"選択したワールドでユーザーを{len(players)}件検出しました")
            platforms = sorted(
                {
                    str(player.platform)
                    for player in players
                    if getattr(player, "platform", None)
                }
            )
            if platforms:
                self._log(f"検出したプラットフォーム: {', '.join(platforms)}")
            self._log(f"ユーザー情報に使用したバックアップ: {backup}")
        except Exception as exc:
            self._show_exception("ユーザー情報を読み込めませんでした", exc)
            self.status_var.set("ユーザー情報の読み込みに失敗しました")
        finally:
            self._set_busy(False)

    def _session_inspection_only(self) -> bool:
        if self.session is None:
            return False
        catalog_blocked = bool(
            self.session.catalog_audit is None
            or not self.session.catalog_audit.ok
        )
        return not self.session.baseline_gvas_roundtrip_identical or catalog_blocked

    def _set_server_safety_notice(self, status: Any) -> None:
        if not getattr(status, "should_warn", False):
            self.server_warning_var.set("")
            return
        if getattr(status, "running", False):
            names = "、".join(getattr(status, "detected_names", ()) or ())
            self.server_warning_var.set(
                "⚠ 安全確認: PalServerが起動中です。閲覧と編集内容の準備はできますが、"
                "保存する前にサーバーを停止してください。"
                + (f"（検出: {names}）" if names else "")
            )
            return
        self.server_warning_var.set(
            "⚠ 安全確認: サーバーの起動状態を確認できませんでした。データ保護のため、"
            "閲覧は続行できますが保存は一時停止します。詳細はログを確認してください。"
        )

    def _require_loaded_selection(self, action: str) -> bool:
        if self.session is not None and self._selection_matches_session():
            return True
        messagebox.showwarning(
            "選択したワールドとユーザーを読み込んでください",
            "選択中のワールドまたはユーザーが読み込み済みセッションと異なります。"
            f"{action}の前に［セーブを読み込む］をクリックしてください。",
            parent=self.root,
        )
        return False

    def _set_session_actions(self, enabled: bool) -> None:
        selection_loaded = enabled and self._selection_matches_session()
        state = "normal" if selection_loaded and not self._busy else "disabled"
        for button in self.action_buttons:
            button.configure(state=state)
        inspection_only = self._session_inspection_only()
        if inspection_only:
            self.import_button.configure(state="disabled")
            self.save_button.configure(state="disabled")
        editable_detail = (
            selection_loaded
            and not self._busy
            and not inspection_only
            and self._detail_record is not None
            and not bool(
                self._form_snapshot.get(
                    "readonly", getattr(self._detail_record, "readonly", True)
                )
            )
        )
        detail_action_state = "normal" if editable_detail else "disabled"
        self.apply_button.configure(state=detail_action_state)
        self.duplicate_button.configure(state=detail_action_state)
        character_button = getattr(self, "character_change_button", None)
        if character_button is not None:
            character_button.configure(state=detail_action_state)

    def _set_busy(self, busy: bool, status: str | None = None) -> None:
        self._busy = busy
        self.root.configure(cursor="wait" if busy else "")
        self.load_button.configure(
            state="disabled" if busy or not self._can_load_selection() else "normal"
        )
        self.backup_button.configure(state="disabled" if busy else "normal")
        for widget, normal_state in self.source_controls:
            state = "disabled" if busy else normal_state
            if not busy and widget is self.world_combo and not self._worlds_by_label:
                state = "disabled"
            if not busy and widget is self.player_combo and not self._players_by_label:
                state = "disabled"
            widget.configure(state=state)
        self._set_session_actions(self._selection_matches_session())
        if status:
            self.status_var.set(status)
        self.root.update_idletasks()

    def _log(self, message: str) -> None:
        if not hasattr(self, "log_text"):
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{stamp}  {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        self.root.update_idletasks()

    def _show_exception(self, title: str, exc: BaseException) -> None:
        message = _japanese_user_text(exc)
        self._log(f"エラー: {message}")
        messagebox.showerror(title, message, parent=self.root)

    def _browse_save(self) -> None:
        current = Path(self.save_var.get()).expanduser()
        initial = current if current.is_dir() else current.parent
        if not initial.exists():
            initial = Path.cwd()
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="PalworldのLevel.savを選択",
            initialdir=str(initial),
            initialfile="Level.sav",
            filetypes=(
                ("Palworld Levelセーブ", "Level.sav"),
                ("SAVファイル", "*.sav"),
                ("すべてのファイル", "*.*"),
            ),
        )
        if chosen:
            self.save_var.set(chosen)
            root = find_palserver_root(Path(chosen))
            if root is not None:
                self.server_var.set(str(root))
            self._refresh_worlds(preferred_level=Path(chosen), quiet=True)
            self._on_source_variable_changed()

    def _load_save(self) -> None:
        save = self.save_var.get().strip()
        uid = self.uid_var.get().strip()
        if not save:
            messagebox.showwarning(
                "セーブを選択してください",
                "セーブフォルダーまたはLevel.savを選択してください。",
                parent=self.root,
            )
            return
        self._capture_current_draft()
        if self.session is not None and (self.session.changes() or self._drafts):
            if not messagebox.askyesno(
                "保留中の編集を破棄しますか？",
                "別のセーブを読み込むと、未保存の編集内容はすべて破棄されます。"
                "続行しますか？",
                parent=self.root,
            ):
                return

        self._set_busy(True, "セーブを読み込み、開始時バックアップを作成しています\u2026")
        self._log(f"読み込み開始: {save}")
        try:
            config = load_config()
            session = SaveSession.open(
                save,
                uid,
                config=config,
                backup_before_open=True,
                log_callback=self._log,
            )
            self.session = session
            self.icon_provider.set_catalog(session.catalog)
            self.save_var.set(str(session.level_path))
            self.uid_var.set(session.target_uid)
            self._drafts.clear()
            self._detail_record = None
            matching_world = next(
                (
                    label
                    for label, world in self._worlds_by_label.items()
                    if self._world_level_path(world) == session.level_path.resolve()
                ),
                None,
            )
            if matching_world is not None:
                self.world_var.set(matching_world)
            try:
                players = discover_players(session.level, session.level_path.parent)
                self._populate_player_selector(
                    players,
                    preferred_uid=session.target_uid,
                    select_first=False,
                )
                self._log(f"Level.savとPlayersからユーザーを{len(players)}件検出しました")
            except Exception as exc:
                self._log(f"ユーザー名検出警告: {exc}")
            self._populate_tree()
            self.status_var.set(
                f"パル{len(session.records)}体を読み込みました"
                f"（編集可能: {len(session.editable_records)}体）"
            )
            self._log(f"開始時バックアップ: {session.opening_backup}")
            self._log(
                "カタログ: "
                f"{session.catalog.catalog_id or 'バージョン情報なし'}; "
                f"件数={session.catalog.counts}"
            )
            if session.catalog_audit is not None:
                self._log(
                    "カタログ/ビルド検証: "
                    + (
                        "正常"
                        if session.catalog_audit.ok
                        else "; ".join(session.catalog_audit.errors)
                    )
                )
            player_new_fields = session.player_palworld_1_0_fields()
            mutation_fields = [
                item for item in player_new_fields if item.get("field") == "MutationCount"
            ]
            if mutation_fields:
                self._log(
                    f"プレイヤーMutationCount: {mutation_fields[0].get('value')}"
                )
            self._set_server_safety_notice(session.server_status)
            if session.catalog_audit is not None and not session.catalog_audit.ok:
                messagebox.showwarning(
                    "ゲームデータカタログ警告",
                    "同梱のパル/スキルカタログがインストール済みサーバービルドと"
                    "一致しないか、整合性検証に失敗しました。未知のIDは保持されますが、"
                    "ID検証が古い可能性があります。\n\n"
                    + "\n".join(session.catalog_audit.errors),
                    parent=self.root,
                )
        except Exception as exc:
            self.session = None
            self._clear_tree_and_detail()
            self._show_exception("セーブを読み込めませんでした", exc)
            self.status_var.set("読み込みに失敗しました")
        finally:
            self._set_busy(False)

    def _clear_tree_and_detail(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._tree_records.clear()
        self._instance_tree_ids.clear()
        self._tree_images.clear()
        self.visible_count_var.set("0体")
        self._clear_detail()

    def _special_passive_summary(self, passive_skills: Any) -> str:
        if self.session is None or not isinstance(passive_skills, (list, tuple)):
            return ""
        tagged: list[str] = []
        for skill in passive_skills:
            labels: list[str] = []
            if self.session.catalog.is_world_tree_passive(str(skill)):
                labels.append("世界樹")
            if self.session.catalog.is_mutation_passive(str(skill)):
                labels.append("突然変異")
            if labels:
                name = self.session.catalog.passive_name(str(skill)) or str(skill)
                tagged.append(f"{name} ({'/'.join(labels)})")
        return _short_list(tagged, limit=150)

    def _skill_display_summary(
        self,
        values: Any,
        *,
        active: bool,
        limit: int = 72,
    ) -> str:
        if self.session is None or not isinstance(values, (list, tuple)):
            return _short_list(values, limit=limit)
        resolver = (
            self.session.catalog.active_name
            if active
            else self.session.catalog.passive_name
        )
        names = [resolver(str(value)) or str(value) for value in values]
        return _short_list(names, limit=limit)

    def _record_matches_filters(self, record: Any, snapshot: dict[str, Any]) -> bool:
        location_filter = self.location_filter_var.get().strip()
        location = _location_label(snapshot.get("location", record.location))
        if location_filter and location_filter != "すべて" and location != location_filter:
            return False

        query = self.search_var.get().strip().casefold()
        if not query:
            return True
        character_id = str(snapshot.get("character_id", ""))
        catalog_name = ""
        if self.session is not None:
            catalog_name = self.session.catalog.character_name(character_id) or ""
        searchable_values = (
            snapshot.get("nickname", ""),
            character_id,
            catalog_name,
            snapshot.get("instance_id", getattr(record, "instance_id", "")),
            location,
            _short_list(snapshot.get("passive_skills"), limit=10000),
            _short_list(snapshot.get("active_skills"), limit=10000),
            self._skill_display_summary(
                snapshot.get("passive_skills"), active=False, limit=10000
            ),
            self._skill_display_summary(
                snapshot.get("active_skills"), active=True, limit=10000
            ),
        )
        haystack = "\n".join(str(value) for value in searchable_values).casefold()
        return all(token in haystack for token in query.split())

    def _on_pal_filter_changed(self, *_args: Any) -> None:
        if self.session is None or not hasattr(self, "tree"):
            return
        selected_instance: str | None = None
        if self._detail_record is not None:
            selected_instance = str(
                self._form_snapshot.get("instance_id")
                or getattr(self._detail_record, "instance_id", "")
            )
        self._capture_current_draft()
        self._populate_tree(select_instance=selected_instance)

    def _populate_tree(self, *, select_instance: str | None = None) -> None:
        if self.session is None:
            self._clear_tree_and_detail()
            return
        self._loading_detail = True
        try:
            for item in self.tree.get_children():
                self.tree.delete(item)
            self._tree_records.clear()
            self._instance_tree_ids.clear()
            self._tree_images.clear()
            visible_count = 0
            for index, record in enumerate(self.session.records):
                snap = _snapshot(record, self.session.catalog)
                if not self._record_matches_filters(record, snap):
                    continue
                iid = f"pal_{index}"
                instance_id = str(snap.get("instance_id") or record.instance_id)
                tags: list[str] = []
                if bool(snap.get("readonly", record.readonly)):
                    tags.append("readonly")
                if instance_id in self._drafts:
                    tags.append("draft")
                character_id = str(snap.get("character_id", ""))
                catalog_name = self.session.catalog.character_name(character_id) or ""
                values = (
                    snap.get("nickname") or catalog_name or character_id,
                    character_id,
                    snap.get("level", ""),
                    self._skill_display_summary(
                        snap.get("passive_skills"), active=False
                    ),
                    self._skill_display_summary(
                        snap.get("active_skills"), active=True
                    ),
                    snap.get("hp_iv", ""),
                    snap.get("attack_iv", ""),
                    snap.get("defense_iv", ""),
                    "はい" if snap.get("awakening", False) else "いいえ",
                    self._special_passive_summary(snap.get("passive_skills", ())),
                    _location_label(snap.get("location", record.location)),
                )
                image = self.icon_provider.get(snap.get("character_id"), size="list")
                insert_options: dict[str, Any] = {
                    "iid": iid,
                    "values": values,
                    "tags": tuple(tags),
                }
                if image is not None:
                    insert_options["image"] = image
                    self._tree_images[iid] = image
                self.tree.insert("", "end", **insert_options)
                self._tree_records[iid] = record
                self._instance_tree_ids[instance_id] = iid
                visible_count += 1
            total = len(self.session.records)
            self.visible_count_var.set(f"{visible_count} / {total}体")
            if select_instance and select_instance in self._instance_tree_ids:
                iid = self._instance_tree_ids[select_instance]
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
            elif self.tree.get_children():
                first = self.tree.get_children()[0]
                self.tree.selection_set(first)
                self.tree.focus(first)
        finally:
            self._loading_detail = False
        selection = self.tree.selection()
        if selection:
            self._fill_detail(self._tree_records[selection[0]])
        else:
            self._clear_detail()

    def _on_tree_select(self, _event: tk.Event[Any] | None = None) -> None:
        if self._loading_detail:
            return
        self._capture_current_draft()
        selection = self.tree.selection()
        if not selection:
            self._clear_detail()
            return
        record = self._tree_records.get(selection[0])
        if record is not None:
            self._fill_detail(record)

    def _widget_text(self, field: str) -> str:
        if field in self.skill_editors:
            return "\n".join(self.skill_editors[field].get_ids())
        if field == "work_suitability" and self.work_suitability_editor is not None:
            return self.work_suitability_editor.get_text()
        if field in self.numeric_editors:
            return self.numeric_editors[field].get_text()
        if field == "character_id":
            shown = self.field_vars[field].get()
            return self._character_label_to_id.get(shown, shown)
        if field in self.field_texts:
            return self.field_texts[field].get("1.0", "end-1c")
        return self.field_vars[field].get()

    def _set_widget_text(self, field: str, value: str) -> None:
        if field in self.skill_editors:
            self.skill_editors[field].set_ids(_parse_field(field, value))
        elif field == "work_suitability" and self.work_suitability_editor is not None:
            self.work_suitability_editor.set_text(value)
        elif field in self.numeric_editors:
            self.numeric_editors[field].set_text(value)
        elif field == "character_id":
            label = self._character_id_to_label.get(value.casefold())
            if label is None and value:
                label = f"不明なパル（既存値を保持）  [{value}]"
                self._character_label_to_id[label] = value
                self._character_id_to_label[value.casefold()] = label
                widget = self.field_widgets.get(field)
                if isinstance(widget, ttk.Combobox):
                    widget.configure(
                        values=tuple(self._character_label_to_id)
                    )
            self.field_vars[field].set(label or "")
        elif field in self.field_texts:
            widget = self.field_texts[field]
            old_state = str(widget.cget("state"))
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", value)
            widget.configure(state=old_state)
        else:
            self.field_vars[field].set(value)

    def _widget_is_enabled(self, field: str) -> bool:
        if field in self.skill_editors:
            return self.skill_editors[field].is_enabled()
        if field == "work_suitability" and self.work_suitability_editor is not None:
            return self.work_suitability_editor.is_enabled()
        if field in self.numeric_editors:
            return self.numeric_editors[field].is_enabled()
        widget = self.field_widgets[field]
        return str(widget.cget("state")) != "disabled"

    def _set_widget_enabled(self, field: str, enabled: bool) -> None:
        widget = self.field_widgets[field]
        if field in self.skill_editors:
            self.skill_editors[field].set_enabled(enabled)
        elif field == "work_suitability" and self.work_suitability_editor is not None:
            self.work_suitability_editor.set_enabled(enabled)
        elif field in self.numeric_editors:
            self.numeric_editors[field].set_enabled(
                enabled and field not in self._legacy_locked_numeric_fields
            )
        elif isinstance(widget, tk.Text):
            widget.configure(state="normal" if enabled else "disabled")
        elif field == "character_id":
            widget.configure(state="readonly" if enabled else "disabled")
        elif isinstance(widget, ttk.Combobox) and (
            FIELD_KINDS[field] == "bool" or field in {"gender", "character_id"}
        ):
            widget.configure(state="readonly" if enabled else "disabled")
        else:
            widget.configure(state="normal" if enabled else "disabled")

    def _field_exists(self, record: Any, field: str, snapshot: dict[str, Any]) -> bool:
        # Palworld 1.0 calculates these values from level, IVs, Souls,
        # condensation, friendship, awakening, and passives.  Normal saves do
        # not serialize writable properties for them; a legacy wrapper must
        # be preserved for inspection rather than presented as an effective
        # game-stat edit.
        if field in DERIVED_READONLY_FIELDS:
            return False
        readonly_fields = snapshot.get("readonly_fields", ())
        if isinstance(readonly_fields, (list, tuple, set)) and (
            "*" in readonly_fields or field in readonly_fields
        ):
            return False
        raw = getattr(record, "save_parameter", {})
        keys = FIELD_RAW_KEYS[field]
        if isinstance(raw, dict) or hasattr(raw, "keys"):
            try:
                if any(key in raw for key in keys):
                    return True
            except TypeError:
                pass
        if field in CREATABLE_UI_FIELDS:
            return True
        return False

    def _bind_derived_preview_inputs(self) -> None:
        """Refresh build-derived limits after an editable formula input changes."""

        for field in DERIVED_PREVIEW_INPUT_FIELDS:
            widget = self.field_widgets.get(field)
            if widget is None:
                continue
            if field in self.numeric_editors:
                widget.bind(
                    "<<BoundedNumericChanged>>",
                    self._on_derived_input_changed,
                    add="+",
                )
            elif field == "awakening":
                widget.bind(
                    "<<ComboboxSelected>>",
                    self._on_derived_input_changed,
                    add="+",
                )
            elif field == "passive_skills":
                widget.bind(
                    "<<SkillSelectionChanged>>",
                    self._on_derived_input_changed,
                    add="+",
                )

    def _projected_preview_state(self) -> dict[str, Any] | None:
        projected = dict(getattr(self, "_form_snapshot", {}) or {})
        for field in DERIVED_PREVIEW_INPUT_FIELDS:
            if field not in getattr(self, "field_widgets", {}):
                continue
            try:
                text = self._widget_text(field)
            except (KeyError, tk.TclError, ValueError):
                return None
            if not str(text).strip():
                continue
            try:
                projected[field] = _parse_field(field, text)
            except (TypeError, ValueError, json.JSONDecodeError):
                return None
        return projected

    def _set_derived_readonly_summary(self) -> None:
        variable = getattr(self, "readonly_vars", {}).get("derived_stats")
        if variable is None:
            return
        variable.set(
            json.dumps(
                {
                    "最大HP": self._derived_stats.get("max_hp"),
                    "攻撃力": self._derived_stats.get("attack"),
                    "防御力": self._derived_stats.get("defense"),
                    "作業速度": self._derived_stats.get("work_speed"),
                    "根拠": "Palworld 1.0ゲームデータから計算（直接保存されない派生値）",
                },
                ensure_ascii=False,
            )
        )

    def _on_derived_input_changed(
        self, _event: tk.Event[Any] | None = None
    ) -> None:
        """Recalculate visible stats and safe HP/EXP ranges while editing."""

        if getattr(self, "_refreshing_derived_preview", False):
            return
        session = getattr(self, "session", None)
        record = getattr(self, "_detail_record", None)
        if session is None or record is None:
            return
        projected = self._projected_preview_state()
        if projected is None:
            return

        self._refreshing_derived_preview = True
        adjustments: list[str] = []
        try:
            calculated = calculate_pal_derived_stats(projected, session.catalog)
            self._derived_stats = {
                field: (
                    int(value)
                    if isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0
                    else None
                )
                for field, value in dict(calculated).items()
                if field in DERIVED_READONLY_FIELDS
            }

            for field in DERIVED_READONLY_FIELDS:
                editor = self.numeric_editors.get(field)
                if editor is None:
                    continue
                value = self._derived_stats.get(field)
                editor.configure_bounds(
                    minimum=0,
                    maximum=value if value is not None else 0,
                    integer=True,
                    resolution=1,
                )
                editor.set_text("" if value is None else str(value))
                editor.set_enabled(False)

            baseline_locks = getattr(
                self, "_baseline_legacy_locked_numeric_fields", set()
            )
            hp_editor = self.numeric_editors.get("hp")
            calculated_hp = self._derived_stats.get("max_hp")
            if hp_editor is not None and "hp" not in baseline_locks:
                if calculated_hp is None:
                    self._legacy_locked_numeric_fields.add("hp")
                    hp_editor.set_enabled(False)
                    adjustments.append("最大HPを確定できないため現在HPを読取専用にしました")
                else:
                    before_hp = hp_editor.get_text()
                    hp_editor.configure_bounds(
                        minimum=0,
                        maximum=min(session.config.max_hp, calculated_hp),
                        integer=False,
                        resolution="0.001",
                    )
                    after_hp = hp_editor.get_text()
                    self._legacy_locked_numeric_fields.discard("hp")
                    editable = (
                        not bool(projected.get("readonly", record.readonly))
                        and not self._session_inspection_only()
                        and self._field_exists(record, "hp", self._form_snapshot)
                    )
                    hp_editor.set_enabled(editable)
                    if before_hp and before_hp != after_hp:
                        adjustments.append(
                            f"現在HPを新しい最大HP {calculated_hp} 以下へ調整しました"
                        )

            exp_editor = self.numeric_editors.get("exp")
            level = projected.get("level")
            if (
                exp_editor is not None
                and "exp" not in baseline_locks
                and isinstance(level, int)
                and not isinstance(level, bool)
            ):
                catalog_max_level = getattr(session.catalog, "max_level", None)
                try:
                    exp_minimum, exp_maximum = exp_bounds_for_level(
                        level,
                        session.catalog,
                        max_level=(
                            catalog_max_level
                            if isinstance(catalog_max_level, int)
                            and not isinstance(catalog_max_level, bool)
                            else None
                        ),
                    )
                except ValueError:
                    pass
                else:
                    catalog_max_exp = getattr(session.catalog, "max_pal_exp", None)
                    configured_max_exp = session.config.max_exp
                    if isinstance(catalog_max_exp, int) and not isinstance(
                        catalog_max_exp, bool
                    ):
                        configured_max_exp = min(
                            configured_max_exp, catalog_max_exp
                        )
                    exp_maximum = min(exp_maximum, configured_max_exp)
                    if exp_minimum <= exp_maximum:
                        before_exp = exp_editor.get_text()
                        exp_editor.configure_bounds(
                            minimum=exp_minimum,
                            maximum=exp_maximum,
                            integer=True,
                            resolution=1,
                        )
                        after_exp = exp_editor.get_text()
                        if before_exp and before_exp != after_exp:
                            adjustments.append(
                                f"経験値をレベル{level}の有効範囲へ調整しました"
                            )

            self._set_derived_readonly_summary()
            base_mode = getattr(self, "_base_mode_text", "")
            if base_mode:
                self.mode_var.set(
                    base_mode
                    + (
                        " 編集中のゲーム上限再計算: " + "。".join(adjustments) + "。"
                        if adjustments
                        else ""
                    )
                )
        finally:
            self._refreshing_derived_preview = False

    def _configure_character_options(
        self, catalog: Any, *, current_id: str = ""
    ) -> None:
        options = [
            (option.display_name, option.character_id)
            for option in build_pal_options(catalog, current_id=current_id)
        ]
        self._character_label_to_id = {
            f"{name}  [{asset_id}]": asset_id for name, asset_id in options
        }
        self._character_id_to_label = {
            asset_id.casefold(): label
            for label, asset_id in self._character_label_to_id.items()
        }
        widget = self.field_widgets.get("character_id")
        if isinstance(widget, ttk.Combobox):
            widget.configure(values=tuple(self._character_label_to_id))

    def _configure_numeric_bounds(
        self,
        config: ToolConfig,
        snapshot: dict[str, Any],
    ) -> None:
        """Bind each bar to build and Pal-specific effective game limits."""

        legacy_locked = getattr(self, "_legacy_locked_numeric_fields", None)
        if legacy_locked is None:
            legacy_locked = set()
            self._legacy_locked_numeric_fields = legacy_locked
        else:
            legacy_locked.clear()
        session = getattr(self, "session", None)
        catalog = getattr(session, "catalog", None)
        catalog_max_level = getattr(catalog, "max_level", None)
        catalog_max_exp = getattr(catalog, "max_pal_exp", None)
        effective_max_exp = config.max_exp
        if isinstance(catalog_max_exp, int) and not isinstance(
            catalog_max_exp, bool
        ):
            effective_max_exp = min(effective_max_exp, catalog_max_exp)
        configured_level_max = config.max_level
        if catalog is not None:
            try:
                configured_level_max = progression_level_cap(
                    catalog,
                    configured_max_level=config.max_level,
                    configured_max_exp=effective_max_exp,
                )
            except ValueError:
                if isinstance(catalog_max_level, int) and not isinstance(
                    catalog_max_level, bool
                ):
                    configured_level_max = min(
                        configured_level_max, catalog_max_level
                    )
        derived = (
            calculate_pal_derived_stats(snapshot, catalog)
            if catalog is not None
            else {}
        )
        self._derived_stats = {
            field: (
                int(value)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0
                else None
            )
            for field, value in dict(derived).items()
            if field in DERIVED_READONLY_FIELDS
        }
        for field, editor in self.numeric_editors.items():
            bounds = _numeric_bounds_for(field, config)
            minimum = bounds.minimum
            maximum = bounds.maximum
            current = snapshot.get(field)

            if field == "level":
                maximum = min(maximum, configured_level_max)
            elif field == "exp" and catalog is not None:
                maximum = min(maximum, effective_max_exp)
                level = snapshot.get("level")
                if isinstance(level, int) and not isinstance(level, bool):
                    try:
                        exp_minimum, exp_maximum = exp_bounds_for_level(
                            level,
                            catalog,
                            max_level=(
                                catalog_max_level
                                if isinstance(catalog_max_level, int)
                                and not isinstance(catalog_max_level, bool)
                                else None
                            ),
                        )
                    except ValueError:
                        pass
                    else:
                        if exp_minimum <= maximum:
                            minimum = max(minimum, exp_minimum)
                            maximum = min(maximum, exp_maximum)
            elif field == "hp":
                calculated_max = self._derived_stats.get("max_hp")
                if calculated_max is None:
                    # Without every formula input, accepting an arbitrary HP
                    # ceiling would reintroduce the exact game-side rejection
                    # this guard is intended to prevent.
                    maximum = current if isinstance(current, (int, float)) else 0
                    if isinstance(current, (int, float)):
                        minimum = min(minimum, Decimal(str(current)))
                    self._legacy_locked_numeric_fields.add(field)
                else:
                    maximum = min(maximum, calculated_max)
                    try:
                        if current is not None and Decimal(str(current)) > Decimal(
                            str(maximum)
                        ):
                            # Preserve special/boss legacy current HP exactly.
                            # JSON validation still permits an explicit repair
                            # downward, but the GUI never silently clamps it.
                            maximum = current
                            self._legacy_locked_numeric_fields.add(field)
                    except (InvalidOperation, TypeError, ValueError):
                        self._legacy_locked_numeric_fields.add(field)
            elif field in DERIVED_READONLY_FIELDS:
                calculated = self._derived_stats.get(field)
                maximum = calculated if calculated is not None else 0

            if field in {"level", "exp", "friendship_points", "hp"} and current is not None:
                try:
                    current_decimal = Decimal(str(current))
                    if current_decimal < Decimal(str(minimum)) or current_decimal > Decimal(
                        str(maximum)
                    ):
                        # editing.py intentionally permits this value only when
                        # unchanged.  Give the bar enough display range to show
                        # it, but lock the control so a selection cannot
                        # silently turn it into a newly invalid edit.
                        minimum = min(Decimal(str(minimum)), current_decimal)
                        maximum = max(Decimal(str(maximum)), current_decimal)
                        self._legacy_locked_numeric_fields.add(field)
                except (InvalidOperation, TypeError, ValueError):
                    self._legacy_locked_numeric_fields.add(field)
            editor.configure_bounds(
                minimum=minimum,
                maximum=maximum,
                integer=(True if field in DERIVED_READONLY_FIELDS else bounds.integer),
                resolution=(1 if field in DERIVED_READONLY_FIELDS else bounds.resolution),
            )

    def _on_character_selected(self, _event: tk.Event[Any] | None = None) -> None:
        if self.session is None:
            return
        character_id = self._widget_text("character_id")
        mastered = self.skill_editors.get("mastered_skills")
        mastered_ids = mastered.get_ids() if mastered is not None else ()
        for picker in self.skill_editors.values():
            picker.set_catalog(
                self.session.catalog,
                character_id=character_id,
                mastered_ids=mastered_ids,
            )

    def _refresh_character_preview(self) -> None:
        """Refresh the hero portrait and labels before a draft is applied."""

        if self.session is None or self._detail_record is None:
            return
        character_id = self._widget_text("character_id")
        catalog_name = self.session.catalog.character_name(character_id) or character_id
        nickname = self._widget_text("nickname").strip()
        self.pal_title_var.set(nickname or catalog_name or "名前なしのパル")
        self.pal_id_var.set(
            f"{catalog_name}  •  {character_id}"
            if catalog_name and catalog_name.casefold() != character_id.casefold()
            else character_id
        )
        image = self.icon_provider.get(character_id, size="list")
        self._portrait_image = image
        self.pal_portrait_label.configure(
            image=image if image is not None else "",
            text="" if image is not None else "画像なし",
        )
        self._on_character_selected()

    def _select_character_id(self, character_id: str) -> None:
        """Accept an exact catalog ID from the separate icon picker."""

        if not character_id or not self._widget_is_enabled("character_id"):
            return
        self._set_widget_text("character_id", character_id)
        self._refresh_character_preview()
        self._on_derived_input_changed()
        self._capture_current_draft()

    def _on_character_id_activate(
        self, _event: tk.Event[Any] | None = None
    ) -> str:
        """Open the Pal list from the ID label, field, mouse, or keyboard."""

        self._open_pal_picker()
        return "break"

    def _open_pal_picker(self) -> None:
        if (
            self.session is None
            or self._detail_record is None
            or not self._widget_is_enabled("character_id")
        ):
            return
        existing = getattr(self, "_pal_picker_dialog", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    return
            except (AttributeError, tk.TclError):
                pass
            self._pal_picker_dialog = None
        dialog = PalPickerDialog(
            self.root,
            self.session.catalog,
            current_id=self._widget_text("character_id"),
            on_select=self._select_character_id,
            icon_provider=self.icon_provider,
            palette=self._theme_palette,
            theme_applier=self._apply_tk_palette,
        )
        self._pal_picker_dialog = dialog

        def clear_dialog(event: tk.Event[Any], *, current: PalPickerDialog = dialog) -> None:
            if event.widget is current and self._pal_picker_dialog is current:
                self._pal_picker_dialog = None

        if hasattr(dialog, "bind"):
            dialog.bind("<Destroy>", clear_dialog, add="+")
        if self._theme_state is not None:
            apply_title_bar_theme(dialog, self._theme_state)

    def _fill_detail(self, record: Any) -> None:
        snapshot = _snapshot(
            record, self.session.catalog if self.session is not None else None
        )
        # Reset this before optional catalog calculation so stale values can
        # never leak between selections when a verified catalog is absent.
        self._derived_stats = {}
        self._baseline_legacy_locked_numeric_fields = set()
        self._detail_record = record
        self._form_snapshot = snapshot
        instance_id = str(snapshot.get("instance_id") or record.instance_id)
        character_id = str(snapshot.get("character_id", ""))
        catalog_name = (
            self.session.catalog.character_name(character_id)
            if self.session is not None
            else None
        )
        nickname = str(snapshot.get("nickname") or "").strip()
        self.pal_title_var.set(nickname or catalog_name or character_id or "名前なしのパル")
        if catalog_name and catalog_name.casefold() != (nickname or "").casefold():
            self.pal_id_var.set(f"{catalog_name}  •  {character_id}")
        else:
            self.pal_id_var.set(character_id)
        gender = _display_value(snapshot.get("gender"), "text", field="gender") or "不明"
        self.pal_summary_var.set(
            f"レベル {snapshot.get('level', '?')}  •  "
            f"{_location_label(snapshot.get('location', record.location))}  •  "
            f"性別 {gender}  •  "
            f"個体値 HP {snapshot.get('hp_iv', '?')} / 攻撃 {snapshot.get('attack_iv', '?')} / "
            f"防御 {snapshot.get('defense_iv', '?')}"
        )
        image = self.icon_provider.get(character_id, size="list")
        self._portrait_image = image
        self.pal_portrait_label.configure(
            image=image if image is not None else "",
            text="" if image is not None else "画像なし",
        )
        draft = self._drafts.get(instance_id, {})
        inspection_only = self._session_inspection_only()
        readonly = bool(snapshot.get("readonly", record.readonly)) or inspection_only
        inferred = bool(snapshot.get("inferred", readonly))
        self._form_baseline_text = {}

        preview_snapshot = _snapshot_with_draft_values(snapshot, draft)
        if self.session is not None:
            # Configure draft-dependent EXP/HP ranges before set_text() below;
            # BoundedNumericEditor intentionally clamps values to its current
            # range, so using the persisted snapshot here would destroy a
            # valid un-applied draft when switching between Pals.
            self._configure_numeric_bounds(self.session.config, preview_snapshot)
            self._baseline_legacy_locked_numeric_fields = set(
                self._legacy_locked_numeric_fields
            )
            preview_character_id = str(
                preview_snapshot.get("character_id", character_id)
            )
            self._configure_character_options(
                self.session.catalog, current_id=preview_character_id
            )
            mastered_ids = preview_snapshot.get("mastered_skills", ())
            if not isinstance(mastered_ids, (list, tuple)):
                mastered_ids = ()
            for picker in self.skill_editors.values():
                picker.set_catalog(
                    self.session.catalog,
                    character_id=preview_character_id,
                    mastered_ids=mastered_ids,
                )

        display_snapshot = dict(snapshot)
        for field in DERIVED_READONLY_FIELDS:
            value = self._derived_stats.get(field)
            if value is not None:
                display_snapshot[field] = value

        for field in FIELD_KINDS:
            text = _display_value(
                display_snapshot.get(field),
                FIELD_KINDS[field],
                field=field,
            )
            self._set_widget_text(field, text)
            self._form_baseline_text[field] = self._widget_text(field)
            if field in draft:
                self._set_widget_text(field, draft[field])
            enabled = not readonly and self._field_exists(record, field, snapshot)
            self._set_widget_enabled(field, enabled)

        if inspection_only:
            reason = (
                "ゲームデータカタログがこのサーバービルドと一致しません"
                if self.session is not None
                and (
                    self.session.catalog_audit is None
                    or not self.session.catalog_audit.ok
                )
                else "未変更のGVASを再シリアライズした結果がバイト単位で一致しません"
            )
            self.mode_var.set(
                f"読取専用: {reason}。このセーブは安全に編集できません。"
            )
        elif readonly:
            reason = _ownership_reason_label(
                getattr(record, "match_reason", "所有権を推定")
            )
            self.mode_var.set(
                f"読取専用: 所有権が推定または共有です（{reason}）。"
                "このレコードは編集できません。"
            )
        else:
            self.mode_var.set(
                "編集可能: 所有者とプレイヤーコンテナが完全一致しました。"
                "未対応または存在しない項目は無効です。"
            )
        if self._legacy_locked_numeric_fields:
            locked_labels = "、".join(
                FIELD_LABELS.get(field, field)
                for field in sorted(self._legacy_locked_numeric_fields)
            )
            self.mode_var.set(
                self.mode_var.get()
                + f" {locked_labels}はゲーム計算上限を確定できないか既存値が上限を"
                "超えるため、元値を保持して読取専用にしています。"
            )
        self._base_mode_text = self.mode_var.get()
        detail_action_state = "normal" if not readonly and not self._busy else "disabled"
        self.apply_button.configure(state=detail_action_state)
        self.duplicate_button.configure(state=detail_action_state)
        self.character_change_button.configure(state=detail_action_state)

        ownership = (
            f"理由={_ownership_reason_label(getattr(record, 'match_reason', ''))}; "
            f"信頼度={CONFIDENCE_LABELS.get(getattr(record, 'confidence', ''), getattr(record, 'confidence', ''))}; "
            f"読取専用={'はい' if readonly else 'いいえ'}; "
            f"推定={'はい' if inferred else 'いいえ'}"
        )
        character_data = (
            self.session.catalog.character_data(str(snapshot.get("character_id", "")))
            if self.session is not None
            else None
        ) or {}
        readonly_values = {
            "owner_uid": snapshot.get("owner_uid", getattr(record, "owner_uid", None)),
            "instance_id": instance_id,
            "container_id": snapshot.get("container_id", getattr(record, "container_id", None)),
            "slot_index": snapshot.get("slot_index", getattr(record, "slot_index", None)),
            "owned_time": snapshot.get("owned_time"),
            "special_passives": self._special_passive_summary(
                snapshot.get("passive_skills", ())
            ),
            "catalog_names": (
                (
                    f"パル={self.session.catalog.character_name(str(snapshot.get('character_id', ''))) or '?'}; "
                    + "パッシブ="
                    + ", ".join(
                        self.session.catalog.passive_name(str(skill)) or str(skill)
                        for skill in snapshot.get("passive_skills", ())
                    )
                    + "; アクティブ="
                    + ", ".join(
                        self.session.catalog.active_name(str(skill)) or str(skill)
                        for skill in snapshot.get("active_skills", ())
                    )
                )
                if self.session is not None
                else ""
            ),
            "partner_skill": character_data.get("partner_skill"),
            "elements": list((character_data.get("elements") or {}).keys())
            if isinstance(character_data.get("elements"), dict)
            else character_data.get("elements"),
            "base_work": character_data.get("work_suitabilities"),
            "added_work": snapshot.get("readonly_metadata", {}).get(
                "work_suitability_added_ranks"
            ),
            "passive_work": snapshot.get("readonly_metadata", {}).get(
                "work_suitability_passive_bonus"
            ),
            "work_exact": {
                "確定": (
                    "はい"
                    if snapshot.get("readonly_metadata", {}).get(
                        "work_suitability_exact"
                    ) is True
                    else "いいえ"
                    if snapshot.get("readonly_metadata", {}).get(
                        "work_suitability_exact"
                    ) is False
                    else "不明"
                ),
                "問題": snapshot.get("readonly_metadata", {}).get(
                    "work_suitability_edit_issues", []
                ),
            },
            "learnset": _short_list(
                [
                    (
                        self.session.catalog.active_name(
                            str(item.get("WazaID", ""))
                        )
                        or item.get("WazaID", "")
                    )
                    for item in (
                        self.session.catalog.learnset(
                            str(snapshot.get("character_id", ""))
                        )
                        if self.session is not None
                        else ()
                    )
                ],
                limit=220,
            ),
            "derived_stats": {
                "最大HP": self._derived_stats.get("max_hp"),
                "攻撃力": self._derived_stats.get("attack"),
                "防御力": self._derived_stats.get("defense"),
                "作業速度": self._derived_stats.get("work_speed"),
                "根拠": "Palworld 1.0ゲームデータから計算（直接保存されない派生値）",
            },
            "location": _location_label(
                snapshot.get("location", getattr(record, "location", ""))
            ),
            "ownership": ownership,
        }
        for name, value in readonly_values.items():
            if isinstance(value, (dict, list, tuple)):
                rendered = json.dumps(json_safe(value), ensure_ascii=False)
            else:
                rendered = "" if value is None else str(value)
            variable = self.readonly_vars.get(name)
            if variable is not None:
                variable.set(rendered)

        raw_payload = {
            "source_path": getattr(record, "source_path", ""),
            "readonly_metadata": snapshot.get("readonly_metadata"),
            "save_parameter": json_safe(dict(getattr(record, "save_parameter", {}) or {})),
        }
        raw = json.dumps(raw_payload, ensure_ascii=False, indent=2, sort_keys=True)
        self.raw_text.configure(state="normal")
        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", raw)
        self.raw_text.configure(state="disabled")

    def _clear_detail(self) -> None:
        self._detail_record = None
        self._form_snapshot = {}
        self._form_baseline_text = {}
        self._derived_stats = {}
        self._baseline_legacy_locked_numeric_fields = set()
        self._base_mode_text = ""
        getattr(self, "_legacy_locked_numeric_fields", set()).clear()
        self.mode_var.set("詳細を表示するパルを選択してください。")
        self.pal_title_var.set("パルを選択してください")
        self.pal_id_var.set("")
        self.pal_summary_var.set("")
        self._portrait_image = None
        self.pal_portrait_label.configure(image="", text="画像なし")
        for field in FIELD_KINDS:
            self._set_widget_text(field, "")
            self._set_widget_enabled(field, False)
        for field in DERIVED_READONLY_FIELDS:
            editor = getattr(self, "numeric_editors", {}).get(field)
            if editor is not None:
                editor.configure_bounds(maximum=0)
        for variable in self.readonly_vars.values():
            variable.set("")
        self.raw_text.configure(state="normal")
        self.raw_text.delete("1.0", "end")
        self.raw_text.configure(state="disabled")
        self.apply_button.configure(state="disabled")
        self.duplicate_button.configure(state="disabled")
        self.character_change_button.configure(state="disabled")

    def _capture_current_draft(self) -> None:
        if self._detail_record is None:
            return
        snapshot = self._form_snapshot
        if bool(snapshot.get("readonly", self._detail_record.readonly)):
            return
        instance_id = str(snapshot.get("instance_id") or self._detail_record.instance_id)
        current = {
            field: self._widget_text(field)
            for field in FIELD_KINDS
            if self._widget_is_enabled(field)
        }
        changed = {
            field: value
            for field, value in current.items()
            if value != self._form_baseline_text.get(field, "")
        }
        if changed:
            self._drafts[instance_id] = current
        else:
            self._drafts.pop(instance_id, None)

    def _patch_from_text(
        self,
        record: Any,
        values: dict[str, str],
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        config = self.session.config if self.session is not None else ToolConfig()
        for field, text in values.items():
            if field not in FIELD_KINDS or not self._field_exists(record, field, snapshot):
                continue
            baseline = (
                _canonical_numeric_display(field, snapshot.get(field), config)
                if field in self.numeric_editors
                else _display_value(
                    snapshot.get(field),
                    FIELD_KINDS[field],
                    field=field,
                )
            )
            if text == baseline:
                continue
            patch[field] = _parse_field(field, text)
        return patch

    def _apply_patch(self, record: Any, values: dict[str, str]) -> Any:
        if self.session is None:
            raise RuntimeError("セーブデータが読み込まれていません")
        if self._session_inspection_only():
            raise PermissionError(
                "GVASラウンドトリップ検証またはゲームデータカタログ／ビルド検証に"
                "失敗したため、このセーブデータは閲覧専用です"
            )
        snapshot = _snapshot(record, self.session.catalog)
        if bool(snapshot.get("readonly", record.readonly)):
            raise PermissionError("推定または共有所有のパルは読取専用です")
        patch = self._patch_from_text(record, values, snapshot)
        if not patch:
            return None
        from .editing import apply_patch_to_pal

        return apply_patch_to_pal(
            record,
            patch,
            self.session.target_uid,
            config=self.session.config,
            catalog=self.session.catalog,
        )

    def _apply_current(self) -> None:
        if (
            self.session is None
            or self._detail_record is None
            or not self._require_loaded_selection("編集内容を適用する")
        ):
            return
        self._capture_current_draft()
        instance_id = self._detail_record.instance_id
        values = self._drafts.get(instance_id)
        if not values:
            messagebox.showinfo(
                "変更なし",
                "このパルでは変更された項目がありません。",
                parent=self.root,
            )
            return
        try:
            result = self._apply_patch(self._detail_record, values)
            self._drafts.pop(instance_id, None)
            self.session.refresh_records()
            self._populate_tree(select_instance=instance_id)
            changed = getattr(result, "changed", True) if result is not None else False
            details = getattr(result, "changes", ()) if result is not None else ()
            self._log(
                f"パルの変更を一時反映: {instance_id}; "
                f"変更あり={'はい' if changed else 'いいえ'}; 項目={details}"
            )
        except Exception as exc:
            self._show_exception("編集内容の検証に失敗しました", exc)

    def _duplicate_current(self) -> None:
        """選択中の確定済みパルを、対象ユーザーのPalBoxへ一時複製する。"""

        if (
            self.session is None
            or self._detail_record is None
            or not self._require_loaded_selection("パルを複製する")
        ):
            return
        if self._session_inspection_only() or bool(
            self._form_snapshot.get("readonly", self._detail_record.readonly)
        ):
            messagebox.showwarning(
                "このパルは複製できません",
                "読取専用または安全検証に合格していないパルは複製できません。",
                parent=self.root,
            )
            return

        self._capture_current_draft()
        source_instance_id = str(
            self._form_snapshot.get("instance_id")
            or self._detail_record.instance_id
        )
        if source_instance_id in self._drafts:
            messagebox.showwarning(
                "未適用の編集内容があります",
                "画面に未適用の編集内容があります。先に［編集内容を適用］をクリックしてから"
                "パルを複製してください。",
                parent=self.root,
            )
            return

        if not messagebox.askyesno(
            "パルを複製しますか？",
            "選択中のパルを、対象ユーザーのパルボックスの最初の空きスロットへ複製します。\n\n"
            "・元のパルは変更しません\n"
            "・複製したパルには新しいInstanceIdを発行します\n"
            "・保存するまではLevel.savへ書き込みません\n\n"
            "続行しますか？",
            icon="warning",
            parent=self.root,
        ):
            return

        self._set_busy(True, "パルを安全に複製しています…")
        try:
            result = self.session.duplicate_pal(source_instance_id)
            self._populate_tree(select_instance=result.new_instance_id)
            self.status_var.set(
                f"複製を一時反映: パルボックス スロット {result.slot_index}"
            )
            self._log(
                "パルを一時複製: "
                f"元={source_instance_id}; 新規={result.new_instance_id}; "
                f"コンテナ={result.container_id}; スロット={result.slot_index}"
            )
            messagebox.showinfo(
                "パルを複製しました",
                "パルボックスへ複製を一時反映しました。\n"
                f"新しいInstanceId: {result.new_instance_id}\n"
                f"スロット: {result.slot_index}\n\n"
                "まだLevel.savには保存していません。［差分を表示］で確認後、"
                "［変更を保存］を実行してください。",
                parent=self.root,
            )
        except Exception as exc:
            self._show_exception("パルの複製に失敗しました", exc)
        finally:
            self._set_busy(False)

    def _stage_all_drafts(self) -> None:
        if self.session is None:
            return
        self._capture_current_draft()
        if not self._drafts:
            return
        drafts = list(self._drafts.items())
        for instance_id, values in drafts:
            record = next(
                (item for item in self.session.records if item.instance_id == instance_id),
                None,
            )
            if record is None:
                raise KeyError(f"編集中のパルが見つかりません: {instance_id}")
            result = self._apply_patch(record, values)
            details = getattr(result, "changes", ()) if result is not None else ()
            self._log(f"下書きを一時反映: {instance_id}; 項目={details}")
            self._drafts.pop(instance_id, None)
        self.session.refresh_records()

    def _create_backup(self) -> None:
        target: str | Path = self.save_var.get().strip()
        if not target:
            messagebox.showwarning(
                "セーブデータを選択してください",
                "先にセーブフォルダーまたはLevel.savを選択してください。",
                parent=self.root,
            )
            return
        self._set_busy(True, "検証付きバックアップを作成しています…")
        try:
            # SaveSession performs the same helper on open and immediately
            # before save.  Manual backup uses it directly because a session is
            # intentionally not required for this action.
            backup = create_backup(target)
            self._log(f"バックアップを作成しました: {backup}")
            self.status_var.set(f"バックアップ完了: {backup.name}")
            messagebox.showinfo("バックアップ完了", str(backup), parent=self.root)
        except Exception as exc:
            self._show_exception("バックアップに失敗しました", exc)
        finally:
            self._set_busy(False)

    def _export_json(self) -> None:
        if self.session is None or not self._require_loaded_selection("JSONをエクスポートする"):
            return
        suggested = f"pals_{self.session.target_uid}.json"
        selected = filedialog.asksaveasfilename(
            parent=self.root,
            title="対象ユーザー所有パルをJSONへエクスポート",
            defaultextension=".json",
            initialfile=suggested,
            filetypes=(("JSONファイル", "*.json"), ("すべてのファイル", "*.*")),
        )
        if not selected:
            return
        destination = Path(selected).expanduser().resolve()
        temporary = destination.with_name(destination.name + ".tmp")
        self._set_busy(True, "JSONをエクスポートしています…")
        try:
            # Include valid values still visible in the detail form; this only
            # stages mutations in memory and never writes Level.sav.
            self._stage_all_drafts()
            self._populate_tree()
            payload = self.session.export_payload()
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, destination)
            self._log(
                f"パル{len(self.session.records)}体をJSONへエクスポートしました: "
                f"{destination}"
            )
            self.status_var.set(f"エクスポート完了: {destination.name}")
        except Exception as exc:
            self._show_exception("JSONエクスポートに失敗しました", exc)
        finally:
            temporary.unlink(missing_ok=True)
            self._set_busy(False)

    def _import_json(self) -> None:
        if self.session is None or not self._require_loaded_selection("JSONをインポートする"):
            return
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="編集済みパルJSONをインポート",
            filetypes=(("JSONファイル", "*.json"), ("すべてのファイル", "*.*")),
        )
        if not selected:
            return
        self._set_busy(True, "インポートするJSONを検証しています…")
        try:
            # Preserve any detail-form draft instead of silently replacing it
            # when the imported payload is staged.
            self._stage_all_drafts()
            payload = json.loads(Path(selected).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("インポートするJSONのルートはオブジェクト形式である必要があります")
            result = self.session.import_payload(payload)
            self.session.refresh_records()
            self._populate_tree()
            changes = self.session.changes()
            warnings = list(getattr(result, "warnings", ()) or ())
            skipped = getattr(result, "skipped_count", 0)
            matched = getattr(result, "matched_count", 0)
            applied = getattr(result, "applied_count", 0)
            self._log(
                f"JSONを一時反映しました（ディスク未保存）: 変更={len(changes)}, "
                f"一致={matched}, 適用={applied}, "
                f"警告={len(warnings)}, スキップ={skipped}"
            )
            if warnings:
                messagebox.showwarning(
                    "JSONインポートの警告",
                    "\n".join(_japanese_user_text(item) for item in warnings[:20]),
                    parent=self.root,
                )
            self._show_diff_dialog(changes, title="JSONインポート後の差分")
        except Exception as exc:
            self._show_exception("JSONインポートに失敗しました", exc)
        finally:
            self._set_busy(False)

    def _view_differences(self) -> None:
        if self.session is None or not self._require_loaded_selection("差分を表示する"):
            return
        try:
            self._stage_all_drafts()
            self._populate_tree(
                select_instance=self._detail_record.instance_id if self._detail_record else None
            )
            self._show_diff_dialog(self.session.changes())
        except Exception as exc:
            self._show_exception("差分を準備できませんでした", exc)

    def _show_diff_dialog(
        self,
        changes: list[dict[str, Any]],
        *,
        title: str = "保存前の差分",
    ) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        screen_width = max(1, dialog.winfo_screenwidth())
        screen_height = max(1, dialog.winfo_screenheight())
        width = min(980, max(1, screen_width - min(32, screen_width - 1)))
        height = min(520, max(1, screen_height - min(64, screen_height - 1)))
        parent_x = self.root.winfo_rootx()
        parent_y = self.root.winfo_rooty()
        x = min(
            max(0, parent_x + (self.root.winfo_width() - width) // 2),
            max(0, screen_width - width),
        )
        y = min(
            max(0, parent_y + (self.root.winfo_height() - height) // 2),
            max(0, screen_height - height),
        )
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        dialog.minsize(min(680, width), min(320, height))
        dialog.transient(self.root)
        if self._theme_palette is not None:
            self._apply_tk_palette(dialog, self._theme_palette)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(1, weight=1)

        diff_summary_label = ttk.Label(
            dialog,
            text=(
                f"検証済みの変更は{len(changes)}項目です。まだディスクには保存していません。"
                if changes
                else "一時反映された変更はありません。ディスクへの保存も行っていません。"
            ),
            padding=8,
            justify=tk.LEFT,
            wraplength=max(140, width - 20),
        )
        diff_summary_label.grid(row=0, column=0, sticky="ew")
        self._bind_label_wrap(diff_summary_label, minimum=140, inset=16)

        frame = ttk.Frame(dialog, padding=(8, 0, 8, 4))
        frame.grid(row=1, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        columns = ("instance", "field", "before", "after")
        tree = ttk.Treeview(frame, columns=columns, show="headings")
        headings = {
            "instance": "パルインスタンスID",
            "field": "項目",
            "before": "変更前",
            "after": "変更後",
        }
        widths = {"instance": 260, "field": 130, "before": 230, "after": 230}
        heading_font = tkfont.nametofont("TkHeadingFont", root=dialog)
        for column in columns:
            tree.heading(column, text=headings[column])
            heading_width = heading_font.measure(headings[column]) + 26
            tree.column(
                column,
                width=max(widths[column], heading_width),
                minwidth=heading_width,
                anchor=tk.W,
            )
        for item in changes:
            before = json.dumps(json_safe(item.get("before")), ensure_ascii=False)
            after = json.dumps(json_safe(item.get("after")), ensure_ascii=False)
            tree.insert(
                "",
                "end",
                values=(
                    item.get("pal_instance_id", ""),
                    item.get("field", ""),
                    before,
                    after,
                ),
            )
        tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        xbar = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=tree.xview)
        xbar.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)

        ttk.Button(dialog, text="閉じる", command=dialog.destroy).grid(
            row=2, column=0, pady=(4, 8)
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        self._clamp_toplevel_to_screen(dialog)
        dialog.grab_set()
        dialog.wait_window()

    def _save_changes(self) -> None:
        if self.session is None or not self._require_loaded_selection("変更を保存する"):
            return
        selected_instance = self._detail_record.instance_id if self._detail_record else None
        try:
            self._stage_all_drafts()
            self._populate_tree(select_instance=selected_instance)
            changes = self.session.changes()
        except Exception as exc:
            self._show_exception("編集内容の検証に失敗しました", exc)
            return
        if not changes:
            messagebox.showinfo(
                "変更なし",
                "保存する変更はありません。",
                parent=self.root,
            )
            return

        # The separate modal is intentional: users see the exact validated diff
        # before they receive the final destructive-action confirmation.
        self._show_diff_dialog(changes, title="保存前の変更内容を確認")
        if not messagebox.askyesno(
            "Level.savを置き換えますか？",
            f"次のLevel.savへ{len(changes)}項目の変更を書き込みます:\n"
            f"{self.session.level_path}\n\n"
            "最初に新しい検証付きバックアップを作成し、一時ファイルの検証後に"
            "安全に置き換えます。続行しますか？",
            icon="warning",
            parent=self.root,
        ):
            self._log("差分確認後に保存をキャンセルしました")
            return

        self._set_busy(
            True,
            "バックアップ作成、一時セーブ書き込み、再読込検証を実行しています…",
        )
        try:
            destination = self.session.save()
            self._set_server_safety_notice(detect_palserver_processes())
            self._drafts.clear()
            self._populate_tree(select_instance=selected_instance)
            self.status_var.set(f"保存完了: {destination.name}")
            self._log(f"保存検証に成功し、安全に置き換えました: {destination}")
            messagebox.showinfo(
                "保存完了",
                f"保存後の再読み込み検証に成功しました:\n{destination}",
                parent=self.root,
            )
        except ServerRunningError as exc:
            status = detect_palserver_processes()
            self._set_server_safety_notice(status)
            self._log(f"安全のため保存を中止しました: {exc}")
            if status.running:
                detail = (
                    "PalServerが起動中です。サーバーを正常に停止してから、もう一度"
                    "［変更を保存］をクリックしてください。"
                )
            else:
                detail = (
                    "PalServerの停止状態を確認できませんでした。プロセスが停止している"
                    "ことを確認してから、もう一度［変更を保存］をクリックしてください。"
                )
            messagebox.showwarning(
                "安全確認のため保存を中止しました",
                f"{detail}\n\n元のLevel.savは置き換えていません。"
                "編集内容はメモリ内に保持されています。",
                parent=self.root,
            )
        except Exception as exc:
            self._show_exception("保存に失敗しました（元ファイルは保護されています）", exc)
        finally:
            self._set_busy(False)

    def _on_close(self) -> None:
        self._capture_current_draft()
        has_changes = bool(self._drafts)
        if self.session is not None:
            try:
                has_changes = has_changes or bool(self.session.changes())
            except Exception:
                has_changes = True
        if has_changes and not messagebox.askyesno(
            "未保存の変更を破棄しますか？",
            "メモリ内に未保存の編集があります。破棄してエディターを終了しますか？",
            parent=self.root,
        ):
            return
        if self._theme_after_id is not None:
            try:
                self.root.after_cancel(self._theme_after_id)
            except tk.TclError:
                pass
            self._theme_after_id = None
        if self._header_resize_after_id is not None:
            try:
                self.root.after_cancel(self._header_resize_after_id)
            except tk.TclError:
                pass
            self._header_resize_after_id = None
        self.root.destroy()


def launch_gui(
    initial_save: str | Path | None = None,
    initial_uid: str = DEFAULT_TARGET_UID,
    *,
    smoke_test: bool = False,
) -> int:
    """Launch the focused Windows GUI and return a process-style exit code."""

    root: tk.Tk | None = None
    try:
        root = tk.Tk()
        app = UIDPalEditorApp(
            root,
            initial_save=initial_save,
            initial_uid=initial_uid,
        )
        if smoke_test:
            root.withdraw()
            root.update_idletasks()
            root.update()
            if app._theme_after_id is not None:
                root.after_cancel(app._theme_after_id)
                app._theme_after_id = None
            if app._header_resize_after_id is not None:
                root.after_cancel(app._header_resize_after_id)
                app._header_resize_after_id = None
            root.destroy()
            return 0
        root.mainloop()
        return 0
    except tk.TclError as exc:
        # A console-visible error is preferable when launched on a headless host
        # (the normal CLI commands remain fully usable there).
        print(f"{TOOL_NAME}のGUIを起動できませんでした: {exc}")
        return 1
    except Exception as exc:
        message = f"{TOOL_NAME}を初期化できませんでした: {exc}"
        try:
            if root is not None and root.winfo_exists():
                messagebox.showerror("GUIの初期化に失敗しました", message, parent=root)
                root.destroy()
        except Exception:
            pass
        print(message)
        return 1


__all__ = ["UIDPalEditorApp", "launch_gui"]
