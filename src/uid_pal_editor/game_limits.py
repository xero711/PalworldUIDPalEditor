"""Build-derived Pal progression limits and read-only stat calculations.

The game does not serialize editable ``MaxHP``, attack, defense, or work-speed
fields for normal Palworld 1.0 Pals.  These helpers mirror the bundled 1.0 AIO
calculation order so the UID editor can display effective values and validate
an explicitly edited current-HP value without inventing derived save fields.

All functions in this module are UI-independent and have no PySide imports.
Unknown or malformed catalog data fails closed instead of guessing a limit.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence


FRIENDSHIP_THRESHOLDS: tuple[tuple[int, int], ...] = (
    (-10_000, -3),
    (-1_000, -2),
    (-1, -1),
    (0, 0),
    (6_000, 1),
    (13_000, 2),
    (21_000, 3),
    (30_000, 4),
    (40_000, 5),
    (55_000, 6),
    (80_000, 7),
    (110_000, 8),
    (150_000, 9),
    (200_000, 10),
)

_DERIVED_STAT_KEYS = ("max_hp", "attack", "defense", "work_speed")
_PASSIVE_EFFECT_TO_STAT = {
    "MaxHP": "max_hp",
    "ShotAttack": "attack",
    "Defense": "defense",
    "CraftSpeed": "work_speed",
}
_SELF_TARGETS = {"ToSelf", "ToSelfAndTrainer"}


def _strict_int(value: Any, name: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name}は整数で指定してください")
    if value < minimum or (maximum is not None and value > maximum):
        valid_range = (
            f"{minimum}～{maximum}" if maximum is not None else f"{minimum}以上"
        )
        raise ValueError(f"{name}は{valid_range}で指定してください")
    return value


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name}は数値で指定してください")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{name}は数値で指定してください") from None
    if not result.is_finite():
        raise ValueError(f"{name}は有限の数値で指定してください")
    return result


def _number(value: Any, name: str) -> float:
    """Return a finite float, matching the bundled AIO formula arithmetic."""

    result = float(_decimal(value, name))
    if not math.isfinite(result):
        raise ValueError(f"{name}は有限の数値で指定してください")
    return result


def friendship_rank(points: int) -> int:
    """Return the audited Palworld 1.0 friendship rank (-3..10)."""

    points = _strict_int(
        points,
        "親密度ポイント",
        -9_223_372_036_854_775_808,
        9_223_372_036_854_775_807,
    )
    for required, rank in reversed(FRIENDSHIP_THRESHOLDS):
        if points >= required:
            return rank
    return FRIENDSHIP_THRESHOLDS[0][1]


def _progression_source(
    source: Any, max_level: int | None
) -> tuple[Mapping[int, int], int]:
    totals = getattr(source, "pal_exp_totals", source)
    if not isinstance(totals, Mapping) or not totals:
        raise ValueError("パル経験値のしきい値を利用できません")
    source_max = getattr(source, "max_level", None)
    selected_max = max_level if max_level is not None else source_max
    if selected_max is None:
        levels = [
            level
            for level in totals
            if isinstance(level, int) and not isinstance(level, bool) and level >= 1
        ]
        if not levels:
            raise ValueError("パル経験値のしきい値に有効なレベルがありません")
        selected_max = max(levels)
    selected_max = _strict_int(selected_max, "最大レベル", 1)

    previous: int | None = None
    for level in range(1, selected_max + 1):
        value = totals.get(level)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"レベル{level}のパル経験値しきい値が無効です")
        if previous is not None and value <= previous:
            raise ValueError(
                f"パル経験値のしきい値がレベル{level}で増加していません"
            )
        previous = value
    return totals, selected_max


def exp_bounds_for_level(
    level: int, source: Any, *, max_level: int | None = None
) -> tuple[int, int]:
    """Return the inclusive valid cumulative-EXP range for one Pal level.

    The maximum-level value is exact: the audited 1.0 save stores the level-80
    threshold itself and does not accumulate an unbounded post-cap value.
    """

    totals, selected_max = _progression_source(source, max_level)
    level = _strict_int(level, "レベル", 1, selected_max)
    lower = totals[level]
    if level == selected_max:
        return lower, lower
    return lower, totals[level + 1] - 1


def effective_max_level(
    source: Any,
    *,
    configured_max_level: int,
    configured_max_exp: int,
) -> int:
    """Return the highest level allowed by both configured progression caps.

    A lower ``max_exp`` must also lower the selectable level ceiling.  Without
    this intersection, changing only Level could auto-generate an EXP
    threshold above the UI/configured maximum and bypass the original scalar
    validation pass.
    """

    configured_max_level = _strict_int(
        configured_max_level, "設定値 max_level", 1
    )
    configured_max_exp = _strict_int(configured_max_exp, "設定値 max_exp", 0)
    totals, game_max_level = _progression_source(source, None)
    level_cap = min(configured_max_level, game_max_level)
    allowed = [
        level
        for level in range(1, level_cap + 1)
        if totals[level] <= configured_max_exp
    ]
    if not allowed:
        raise ValueError(
            "設定値 max_exp がレベル1のパル経験値しきい値を下回っています"
        )
    return max(allowed)


def level_for_exp(
    exp: int, source: Any, *, max_level: int | None = None
) -> int:
    """Return the level represented by a valid cumulative Pal EXP value."""

    totals, selected_max = _progression_source(source, max_level)
    exp = _strict_int(exp, "経験値", 0, totals[selected_max])
    for level in range(selected_max, 0, -1):
        if exp >= totals[level]:
            return level
    # A well-formed table starts at zero, but keep this guard fail-closed.
    raise ValueError("経験値がレベル1のしきい値を下回っています")


def _short_enum(value: str) -> str:
    return value.rsplit("::", 1)[-1]


def _passive_effect_percentages(
    passive_ids: Iterable[str],
    passive_metadata: Mapping[str, Mapping[str, Any]],
) -> dict[str, Decimal | None]:
    """Sum explicitly self-targeted derived-stat passive percentages."""

    result: dict[str, Decimal | None] = {
        key: Decimal(0) for key in _DERIVED_STAT_KEYS
    }
    folded_metadata = {
        _short_enum(str(asset)).casefold(): metadata
        for asset, metadata in passive_metadata.items()
        if isinstance(asset, str) and isinstance(metadata, Mapping)
    }
    for passive_id in passive_ids:
        if not isinstance(passive_id, str) or not passive_id:
            return {key: None for key in _DERIVED_STAT_KEYS}
        metadata = folded_metadata.get(_short_enum(passive_id).casefold())
        if metadata is None:
            # An unknown passive could affect any derived stat.
            return {key: None for key in _DERIVED_STAT_KEYS}
        for index in range(1, 5):
            raw_effect_type = metadata.get(f"efftype{index}")
            if raw_effect_type is None:
                continue
            if not isinstance(raw_effect_type, str):
                return {key: None for key in _DERIVED_STAT_KEYS}
            stat = _PASSIVE_EFFECT_TO_STAT.get(_short_enum(raw_effect_type))
            if stat is None:
                continue
            raw_target = metadata.get(f"target_type{index}")
            if not isinstance(raw_target, str):
                result[stat] = None
                continue
            if _short_enum(raw_target) not in _SELF_TARGETS:
                continue
            try:
                amount = _decimal(
                    metadata.get(f"effect{index}"), "パッシブ効果値"
                )
            except ValueError:
                result[stat] = None
                continue
            if result[stat] is not None:
                result[stat] += amount
    return result


def self_passive_max_hp_percent(
    passive_ids: Iterable[str],
    passive_metadata: Mapping[str, Mapping[str, Any]],
) -> float | None:
    """Return the summed self-targeted ``MaxHP`` percentage, or ``None``."""

    value = _passive_effect_percentages(passive_ids, passive_metadata)["max_hp"]
    return float(value) if value is not None else None


def _stat_block(
    character_metadata: Mapping[str, Any], *, prefer_scaling: bool
) -> Mapping[str, Any]:
    first = "scaling" if prefer_scaling else "stats"
    second = "stats" if prefer_scaling else "scaling"
    value = character_metadata.get(first) or character_metadata.get(second)
    if not isinstance(value, Mapping):
        raise ValueError(
            f"キャラクターメタデータに{first}/{second}の能力値ブロックがありません"
        )
    return value


def _passive_multiplier(percent: Any) -> float:
    value = _number(percent, "パッシブ効果率")
    if value <= -100:
        raise ValueError("パッシブ効果率は-100より大きい値を指定してください")
    return 1.0 + value / 100.0


def calculate_pal_max_hp(
    character_metadata: Mapping[str, Any],
    *,
    level: int,
    hp_iv: int = 0,
    soul_rank: int = 0,
    condensation_rank: int = 1,
    friendship_points: int = 0,
    awakening: bool = False,
    passive_percent: Any = 0,
) -> int:
    """Calculate display-unit maximum HP using the bundled 1.0 AIO order."""

    level = _strict_int(level, "レベル", 1)
    hp_iv = _strict_int(hp_iv, "HP IV", 0, 100)
    soul_rank = _strict_int(soul_rank, "HPソウル強化値", 0, 20)
    condensation_rank = _strict_int(condensation_rank, "濃縮ランク", 1, 5)
    rank = friendship_rank(friendship_points)
    if not isinstance(awakening, bool):
        raise ValueError("覚醒状態は真偽値で指定してください")

    stats = _stat_block(character_metadata, prefer_scaling=True)
    hp_scaling = _number(stats.get("hp"), "HPスケーリング値")
    friendship_hp = _number(
        character_metadata.get("friendship_hp", 0), "親密度HPスケーリング値"
    )
    condenser_bonus = max(0, condensation_rank - 1) * 0.05
    condenser = 1.0 + condenser_bonus
    iv_multiplier = 1.0 + hp_iv * 0.3 / 100
    base = math.floor(500 + 5 * level + hp_scaling * 0.5 * level * iv_multiplier)
    base_with_condensation = math.floor(base * condenser)
    trust = int(level * rank * friendship_hp * 0.65 * condenser + 0.5)
    awake = (
        math.floor(hp_scaling * level * 0.065 * condenser)
        if awakening and hp_scaling
        else 0
    )
    soul_multiplier = 1.0 + soul_rank * 0.03
    return math.floor(
        (base_with_condensation + trust + awake)
        * soul_multiplier
        * _passive_multiplier(passive_percent)
    )


def calculate_pal_attack(
    character_metadata: Mapping[str, Any],
    *,
    level: int,
    attack_iv: int = 0,
    soul_rank: int = 0,
    condensation_rank: int = 1,
    friendship_points: int = 0,
    awakening: bool = False,
    passive_percent: Any = 0,
) -> int:
    """Calculate effective ranged attack using the bundled 1.0 AIO order."""

    level = _strict_int(level, "レベル", 1)
    attack_iv = _strict_int(attack_iv, "攻撃IV", 0, 100)
    soul_rank = _strict_int(soul_rank, "攻撃ソウル強化値", 0, 20)
    condensation_rank = _strict_int(condensation_rank, "濃縮ランク", 1, 5)
    rank = friendship_rank(friendship_points)
    if not isinstance(awakening, bool):
        raise ValueError("覚醒状態は真偽値で指定してください")

    stats = _stat_block(character_metadata, prefer_scaling=False)
    scaling = _number(stats.get("shot_attack"), "遠距離攻撃スケーリング値")
    friendship_scaling = _number(
        character_metadata.get("friendship_shotattack", 0),
        "親密度攻撃スケーリング値",
    )
    condenser_bonus = max(0, condensation_rank - 1) * 0.05
    condenser = 1.0 + condenser_bonus
    iv_multiplier = 1.0 + attack_iv * 0.3 / 100
    base = math.floor(
        math.floor(1.5 * level)
        + scaling * 0.075 * level * iv_multiplier * condenser
    )
    trust_base = level * rank * friendship_scaling / 10.2
    trust = math.floor(trust_base) + math.floor(trust_base * condenser_bonus)
    awake = (
        math.floor(scaling * level * iv_multiplier * 0.009)
        if awakening
        else 0
    )
    soul_multiplier = 1.0 + soul_rank * 0.03
    return math.floor(
        (base + trust + awake)
        * soul_multiplier
        * _passive_multiplier(passive_percent)
    )


def calculate_pal_defense(
    character_metadata: Mapping[str, Any],
    *,
    level: int,
    defense_iv: int = 0,
    soul_rank: int = 0,
    condensation_rank: int = 1,
    friendship_points: int = 0,
    awakening: bool = False,
    passive_percent: Any = 0,
) -> int:
    """Calculate effective defense using the bundled 1.0 AIO order."""

    level = _strict_int(level, "レベル", 1)
    defense_iv = _strict_int(defense_iv, "防御IV", 0, 100)
    soul_rank = _strict_int(soul_rank, "防御ソウル強化値", 0, 20)
    condensation_rank = _strict_int(condensation_rank, "濃縮ランク", 1, 5)
    rank = friendship_rank(friendship_points)
    if not isinstance(awakening, bool):
        raise ValueError("覚醒状態は真偽値で指定してください")

    stats = _stat_block(character_metadata, prefer_scaling=True)
    scaling = _number(stats.get("defense"), "防御スケーリング値")
    friendship_scaling = _number(
        character_metadata.get("friendship_defense", 0),
        "親密度防御スケーリング値",
    )
    condenser_bonus = max(0, condensation_rank - 1) * 0.05
    condenser = 1.0 + condenser_bonus
    iv_multiplier = 1.0 + defense_iv * 0.3 / 100
    base = math.floor(
        math.floor(0.75 * level)
        + scaling * 0.075 * level * iv_multiplier * condenser
    )
    trust = math.floor(level * rank * friendship_scaling / 10.2 * condenser)
    awake = (
        math.floor(scaling * level * iv_multiplier * 0.009)
        if awakening
        else 0
    )
    soul_multiplier = 1.0 + soul_rank * 0.03
    return math.floor(
        (base + trust + awake)
        * soul_multiplier
        * _passive_multiplier(passive_percent)
    )


def calculate_pal_work_speed(
    character_metadata: Mapping[str, Any],
    *,
    level: int,
    soul_rank: int = 0,
    condensation_rank: int = 1,
    passive_percent: Any = 0,
) -> int:
    """Calculate effective work speed using the bundled 1.0 AIO order."""

    level = _strict_int(level, "レベル", 1)
    soul_rank = _strict_int(soul_rank, "作業速度ソウル強化値", 0, 20)
    condensation_rank = _strict_int(condensation_rank, "濃縮ランク", 1, 5)
    stats = _stat_block(character_metadata, prefer_scaling=False)
    craft_speed = _number(stats.get("craft_speed", 100), "作業速度スケーリング値")
    condenser_bonus = max(0, condensation_rank - 1) * 0.05
    base = 70
    if condensation_rank > 1:
        base += math.floor(craft_speed * condenser_bonus * level / 57)
    soul_multiplier = 1.0 + soul_rank * 0.03
    return int(
        base * soul_multiplier * _passive_multiplier(passive_percent) + 0.5
    )


def _state_int(
    state: Mapping[str, Any], key: str, default: int | None, minimum: int, maximum: int
) -> int:
    value = state.get(key, default)
    if value is None:
        raise ValueError(f"{key}がありません")
    return _strict_int(value, key, minimum, maximum)


def calculate_pal_derived_stats(
    state: Mapping[str, Any], catalog: Any
) -> Mapping[str, int | None]:
    """Return effective Pal stats from a snake-case UID-editor snapshot.

    Each result is independent where possible.  For example, malformed HP IV
    makes only ``max_hp`` unknown, while work speed remains available.  An
    unknown passive makes all values unknown because its effects cannot be
    classified safely.
    """

    result: dict[str, int | None] = {key: None for key in _DERIVED_STAT_KEYS}
    if not isinstance(state, Mapping):
        return result
    character_id = state.get("character_id")
    if not isinstance(character_id, str) or not character_id:
        return result
    character_data = getattr(catalog, "character_data", None)
    if not callable(character_data):
        return result
    metadata = character_data(character_id)
    if not isinstance(metadata, Mapping):
        return result

    passive_ids = state.get("passive_skills", ())
    if not isinstance(passive_ids, Sequence) or isinstance(
        passive_ids, (str, bytes, bytearray)
    ):
        return result
    passive_metadata = getattr(catalog, "passive_skill_metadata", None)
    if not isinstance(passive_metadata, Mapping):
        return result
    passive_effects = _passive_effect_percentages(passive_ids, passive_metadata)
    if all(value is None for value in passive_effects.values()):
        return result

    max_level = getattr(catalog, "max_level", None)
    if not isinstance(max_level, int) or isinstance(max_level, bool):
        max_level = 100
    try:
        level = _state_int(state, "level", None, 1, max_level)
        condensation = _state_int(state, "condensation_rank", 1, 1, 5)
    except ValueError:
        return result

    try:
        friendship_points = _state_int(
            state,
            "friendship_points",
            0,
            -9_223_372_036_854_775_808,
            9_223_372_036_854_775_807,
        )
        awakening = state.get("awakening", False)
        if not isinstance(awakening, bool):
            raise ValueError("覚醒状態は真偽値で指定してください")
    except ValueError:
        friendship_points = -1
        awakening = None

    if passive_effects["max_hp"] is not None and awakening is not None:
        try:
            result["max_hp"] = calculate_pal_max_hp(
                metadata,
                level=level,
                hp_iv=_state_int(state, "hp_iv", 0, 0, 100),
                soul_rank=_state_int(state, "soul_hp", 0, 0, 20),
                condensation_rank=condensation,
                friendship_points=friendship_points,
                awakening=awakening,
                passive_percent=passive_effects["max_hp"],
            )
        except ValueError:
            pass

    if passive_effects["attack"] is not None and awakening is not None:
        try:
            result["attack"] = calculate_pal_attack(
                metadata,
                level=level,
                attack_iv=_state_int(state, "attack_iv", 0, 0, 100),
                soul_rank=_state_int(state, "soul_attack", 0, 0, 20),
                condensation_rank=condensation,
                friendship_points=friendship_points,
                awakening=awakening,
                passive_percent=passive_effects["attack"],
            )
        except ValueError:
            pass

    if passive_effects["defense"] is not None and awakening is not None:
        try:
            result["defense"] = calculate_pal_defense(
                metadata,
                level=level,
                defense_iv=_state_int(state, "defense_iv", 0, 0, 100),
                soul_rank=_state_int(state, "soul_defense", 0, 0, 20),
                condensation_rank=condensation,
                friendship_points=friendship_points,
                awakening=awakening,
                passive_percent=passive_effects["defense"],
            )
        except ValueError:
            pass

    if passive_effects["work_speed"] is not None:
        try:
            result["work_speed"] = calculate_pal_work_speed(
                metadata,
                level=level,
                soul_rank=_state_int(state, "soul_work_speed", 0, 0, 20),
                condensation_rank=condensation,
                passive_percent=passive_effects["work_speed"],
            )
        except ValueError:
            pass
    return result


__all__ = [
    "FRIENDSHIP_THRESHOLDS",
    "calculate_pal_attack",
    "calculate_pal_defense",
    "calculate_pal_derived_stats",
    "calculate_pal_max_hp",
    "calculate_pal_work_speed",
    "effective_max_level",
    "exp_bounds_for_level",
    "friendship_rank",
    "level_for_exp",
    "self_passive_max_hp_percent",
]
