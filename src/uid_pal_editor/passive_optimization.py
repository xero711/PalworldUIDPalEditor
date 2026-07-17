"""Catalog-driven passive presets for exported Pal JSON documents.

The WPF frontend stages the returned full export document and still sends it
through the normal import validator before a save is written.  This module is
therefore deliberately limited to choosing audited, selectable passive IDs and
making the one dependent scalar adjustment required for a valid patch: current
HP is clamped when replacing passives lowers the game-derived maximum HP.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import math
from typing import Any, Mapping, MutableMapping

from .game_limits import calculate_pal_derived_stats
from .identifiers import normalize_uid


PASSIVE_PROFILES: Mapping[str, tuple[str, ...]] = {
    "base": (
        "CraftSpeed_up3",
        "Rare",
        "CraftSpeed_up2",
        "CraftSpeed_up1",
    ),
    "farm": (
        "PAL_Sanity_Down_2",
        "PAL_FullStomach_Down_2",
        "PAL_Sanity_Down_1",
        "PAL_FullStomach_Down_1",
    ),
    "movement": (
        "Legend",
        "MoveSpeed_up_3",
        "MoveSpeed_up_2",
        "MoveSpeed_up_1",
    ),
}

COMBAT_CORE_PASSIVE_IDS: tuple[str, ...] = (
    "PAL_ALLAttack_up3",
    "Noukin",
    "CoolTimeReduction_Up_1",
)

ELEMENT_EMPEROR_PASSIVE_IDS: Mapping[str, str] = {
    "Normal": "ElementBoost_Normal_2_PAL",
    "Fire": "ElementBoost_Fire_2_PAL",
    "Water": "ElementBoost_Aqua_2_PAL",
    "Electricity": "ElementBoost_Thunder_2_PAL",
    "Leaf": "ElementBoost_Leaf_2_PAL",
    "Dark": "ElementBoost_Dark_2_PAL",
    "Dragon": "ElementBoost_Dragon_2_PAL",
    "Earth": "ElementBoost_Earth_2_PAL",
    "Ice": "ElementBoost_Ice_2_PAL",
}

# Only exact dual-element forms receive these candidates.  Nushi is
# intentionally absent: its +20/+20 boosts must not displace a selectable +30
# emperor trait merely because it covers two elements.
EXACT_DUAL_ELEMENT_PASSIVE_IDS: Mapping[frozenset[str], str] = {
    frozenset(("Fire", "Electricity")): "EternalFlame",
    frozenset(("Dark", "Ice")): "Witch",
    frozenset(("Dark", "Dragon")): "Invader",
    frozenset(("Normal", "Leaf")): "Salvation",
}

SUPPORTED_PROFILES: tuple[str, ...] = (*PASSIVE_PROFILES, "combat")
_SELF_TARGETS = frozenset(("ToSelf", "ToSelfAndTrainer"))


@dataclass(frozen=True, slots=True)
class PassiveOptimizationSummary:
    """Metadata consumed by the WPF confirmation/status UI."""

    instance_id: str
    profile: str
    passive_ids: tuple[str, ...]
    passive_names: tuple[str, ...]
    detected_elements: tuple[str, ...]
    effect_totals: Mapping[str, float]
    changed_fields: tuple[str, ...]
    derived_stats: Mapping[str, int | None]
    derived_max_hp: int | None
    hp_before: int | float | None
    hp_after: int | float | None
    hp_adjusted: bool


def _short_enum(value: str) -> str:
    return value.rsplit("::", 1)[-1]


def _is_writable(snapshot: Mapping[str, Any], field: str) -> bool:
    readonly = snapshot.get("readonly_fields", ())
    if not isinstance(readonly, (list, tuple, set, frozenset)):
        readonly = ()
    return "*" not in readonly and field not in readonly


def _finite_decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{label}は有限の数値である必要があります")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{label}は有限の数値である必要があります") from None
    if not result.is_finite():
        raise ValueError(f"{label}は有限の数値である必要があります")
    return result


def _json_number(value: Any, label: str) -> tuple[Decimal, int | float]:
    numeric = _finite_decimal(value, label)
    if isinstance(value, int) and not isinstance(value, bool):
        return numeric, value
    converted = float(numeric)
    if not math.isfinite(converted):
        raise ValueError(f"{label}はJSONへ出力できる有限の数値である必要があります")
    return numeric, converted


def _passive_effects(
    catalog: Any, passive_id: str
) -> tuple[tuple[str, Decimal, str], ...]:
    metadata = catalog.passive_data(passive_id)
    if not isinstance(metadata, Mapping):
        raise ValueError(f"パッシブ効果メタデータを取得できません: {passive_id}")

    result: list[tuple[str, Decimal, str]] = []
    for index in range(1, 5):
        raw_type = metadata.get(f"efftype{index}")
        if not isinstance(raw_type, str) or not raw_type:
            raise ValueError(
                f"パッシブ効果種別が不正です: {passive_id}.efftype{index}"
            )
        effect_type = _short_enum(raw_type)
        if effect_type == "no":
            continue
        raw_target = metadata.get(f"target_type{index}")
        if not isinstance(raw_target, str) or not raw_target:
            raise ValueError(
                f"パッシブ効果対象が不正です: {passive_id}.target_type{index}"
            )
        amount = _finite_decimal(
            metadata.get(f"effect{index}"),
            f"{passive_id}.effect{index}",
        )
        result.append((effect_type, amount, _short_enum(raw_target)))
    return tuple(result)


def _self_effect_totals(
    catalog: Any, passive_ids: tuple[str, ...]
) -> dict[str, float]:
    totals: dict[str, Decimal] = {}
    for passive_id in passive_ids:
        for effect_type, amount, target in _passive_effects(catalog, passive_id):
            if target not in _SELF_TARGETS or amount == 0:
                continue
            totals[effect_type] = totals.get(effect_type, Decimal(0)) + amount
    return {
        effect_type: float(amount)
        for effect_type, amount in sorted(totals.items(), key=lambda item: item[0])
    }


def _canonical_pal_context(
    catalog: Any, character_id: Any
) -> tuple[str, Mapping[str, Any], tuple[str, ...]]:
    if not isinstance(character_id, str) or not character_id:
        raise ValueError("CharacterIDがありません")
    canonicalize = getattr(catalog, "canonical_character_id", None)
    is_pal_character = getattr(catalog, "is_pal_character", None)
    if not callable(canonicalize) or not callable(is_pal_character):
        raise ValueError("カタログにCharacterID互換性情報がありません")
    canonical = canonicalize(character_id)
    if not isinstance(canonical, str) or not canonical or not is_pal_character(canonical):
        raise ValueError(f"選択したCharacterIDはパルとして検証できません: {character_id}")
    metadata = catalog.character_data(canonical)
    if not isinstance(metadata, Mapping):
        raise ValueError(f"CharacterIDメタデータを取得できません: {canonical}")

    raw_elements = metadata.get("elements")
    elements: list[str] = []
    if isinstance(raw_elements, Mapping):
        known_elements = getattr(catalog, "element_ids", frozenset())
        for raw_element in raw_elements:
            if not isinstance(raw_element, str) or not raw_element:
                raise ValueError(f"属性メタデータが不正です: {canonical}")
            if known_elements and raw_element not in known_elements:
                raise ValueError(
                    f"カタログにない属性がCharacterIDへ設定されています: "
                    f"{canonical} / {raw_element}"
                )
            if raw_element not in elements:
                elements.append(raw_element)
    elif raw_elements is not None:
        raise ValueError(f"属性メタデータが不正です: {canonical}")
    return canonical, metadata, tuple(elements)


def _element_boost_score(
    catalog: Any,
    passive_id: str,
    detected_elements: tuple[str, ...],
) -> tuple[Decimal, int]:
    boost_by_element: dict[str, Decimal] = {}
    for effect_type, amount, target in _passive_effects(catalog, passive_id):
        if target not in _SELF_TARGETS or not effect_type.startswith("ElementBoost_"):
            continue
        element = effect_type.removeprefix("ElementBoost_")
        boost_by_element[element] = boost_by_element.get(element, Decimal(0)) + amount
    score = sum(
        (boost_by_element.get(element, Decimal(0)) for element in detected_elements),
        Decimal(0),
    )
    coverage = sum(boost_by_element.get(element, Decimal(0)) > 0 for element in detected_elements)
    return score, coverage


def _combat_element_passive(
    catalog: Any, detected_elements: tuple[str, ...]
) -> str:
    if not detected_elements:
        raise ValueError("属性を検出できないパルには戦闘最適化を適用できません")
    candidates: list[str] = []
    for element in detected_elements:
        passive_id = ELEMENT_EMPEROR_PASSIVE_IDS.get(element)
        if passive_id is None:
            raise ValueError(f"対応する属性強化パッシブがありません: {element}")
        if passive_id not in candidates:
            candidates.append(passive_id)
    if len(detected_elements) == 2:
        dual_id = EXACT_DUAL_ELEMENT_PASSIVE_IDS.get(frozenset(detected_elements))
        if dual_id is not None and dual_id not in candidates:
            candidates.append(dual_id)

    # Score first, then prefer wider detected-element coverage.  Remaining ties
    # retain the explicit candidate order: CharacterID element order for the
    # emperor traits, followed by the exact-dual declaration.
    scored = [
        (*_element_boost_score(catalog, passive_id, detected_elements), -index, passive_id)
        for index, passive_id in enumerate(candidates)
    ]
    score, _coverage, _priority, selected = max(scored)
    if score <= 0:
        raise ValueError(
            "検出属性へ有効な属性強化パッシブをカタログから解決できません"
        )
    return selected


def resolve_passive_profile(
    catalog: Any,
    character_id: Any,
    profile: Any,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve one four-slot preset and detected CharacterID elements."""

    if not isinstance(profile, str) or not profile.strip():
        raise ValueError("profileを指定してください")
    normalized_profile = profile.strip().casefold()
    if normalized_profile not in SUPPORTED_PROFILES:
        raise ValueError(
            "未対応のprofileです: "
            f"{profile}（選択可能: {', '.join(SUPPORTED_PROFILES)}）"
        )

    canonical, _metadata, detected_elements = _canonical_pal_context(
        catalog, character_id
    )
    if normalized_profile == "combat":
        requested = (
            *COMBAT_CORE_PASSIVE_IDS,
            _combat_element_passive(catalog, detected_elements),
        )
    else:
        requested = PASSIVE_PROFILES[normalized_profile]

    if len(requested) != 4 or len({value.casefold() for value in requested}) != 4:
        raise ValueError(f"{normalized_profile} profileの4枠定義が不正です")
    allowed = catalog.passive_skill_ids_for_character(canonical)
    if isinstance(allowed, (str, bytes)):
        raise ValueError("選択可能パッシブ一覧が不正です")
    allowed_identities = {
        str(value).rsplit("::", 1)[-1].casefold()
        for value in allowed
        if isinstance(value, str) and value
    }
    missing = [
        passive_id
        for passive_id in requested
        if passive_id.casefold() not in allowed_identities
    ]
    if missing:
        raise ValueError(
            "profileに必要な選択可能パッシブがカタログにありません: "
            + ", ".join(missing)
        )
    # Validate all four structured rows even when a fixed profile does not use
    # their effects for selection.
    for passive_id in requested:
        _passive_effects(catalog, passive_id)
    return tuple(requested), detected_elements


def optimize_passives_snapshot(
    snapshot: Mapping[str, Any],
    *,
    profile: str,
    catalog: Any,
) -> tuple[dict[str, Any], PassiveOptimizationSummary]:
    """Return one exported Pal snapshot with a verified passive preset."""

    if not isinstance(snapshot, Mapping):
        raise ValueError("パル情報はJSONオブジェクト形式である必要があります")
    if bool(snapshot.get("readonly")) or not _is_writable(snapshot, "passive_skills"):
        raise ValueError("読取専用のパルはパッシブ最適化できません")

    instance_id = normalize_uid(
        snapshot.get("pal_instance_id", snapshot.get("instance_id"))
    )
    normalized_profile = profile.strip().casefold() if isinstance(profile, str) else profile
    passive_ids, detected_elements = resolve_passive_profile(
        catalog,
        snapshot.get("character_id"),
        normalized_profile,
    )
    passive_names = tuple(
        name if isinstance(name := catalog.passive_name(value), str) and name else value
        for value in passive_ids
    )
    effect_totals = _self_effect_totals(catalog, passive_ids)

    result: dict[str, Any] = deepcopy(dict(snapshot))
    changed: list[str] = []
    if result.get("passive_skills") != list(passive_ids):
        result["passive_skills"] = list(passive_ids)
        changed.append("passive_skills")

    hp_before: int | float | None = None
    hp_after: int | float | None = None
    hp_decimal: Decimal | None = None
    if "hp" in snapshot:
        hp_decimal, hp_before = _json_number(snapshot.get("hp"), "現在HP")
        hp_after = hp_before

    derived_stats = calculate_pal_derived_stats(result, catalog)
    raw_max_hp = derived_stats.get("max_hp")
    derived_max_hp = (
        raw_max_hp
        if isinstance(raw_max_hp, int) and not isinstance(raw_max_hp, bool)
        else None
    )
    hp_adjusted = False
    if hp_decimal is not None:
        if derived_max_hp is None:
            raise ValueError(
                "パッシブ置換後のゲーム計算上の最大HPを安全に確定できません"
            )
        if hp_decimal > Decimal(derived_max_hp):
            if not _is_writable(snapshot, "hp"):
                raise ValueError(
                    "パッシブ置換後の現在HPを最大HP以下へ調整できない読取専用レコードです"
                )
            result["hp"] = derived_max_hp
            hp_after = derived_max_hp
            hp_adjusted = True
            changed.append("hp")

    return result, PassiveOptimizationSummary(
        instance_id=instance_id,
        profile=str(normalized_profile),
        passive_ids=passive_ids,
        passive_names=passive_names,
        detected_elements=detected_elements,
        effect_totals=effect_totals,
        changed_fields=tuple(dict.fromkeys(changed)),
        derived_stats={
            field: (
                value
                if isinstance(value, int) and not isinstance(value, bool)
                else None
            )
            for field, value in derived_stats.items()
            if field in {"max_hp", "attack", "defense", "work_speed"}
        },
        derived_max_hp=derived_max_hp,
        hp_before=hp_before,
        hp_after=hp_after,
        hp_adjusted=hp_adjusted,
    )


def optimize_passives_export_payload(
    payload: Mapping[str, Any],
    instance_id: Any,
    *,
    profile: str,
    catalog: Any,
) -> tuple[dict[str, Any], PassiveOptimizationSummary]:
    """Optimize exactly one Pal in an exported session JSON document."""

    if not isinstance(payload, Mapping):
        raise ValueError("エクスポートJSONのルートが不正です")
    wanted = normalize_uid(instance_id)
    result: dict[str, Any] = deepcopy(dict(payload))
    pals = result.get("pals")
    if not isinstance(pals, list):
        raise ValueError("エクスポートJSONにpals配列がありません")

    matches: list[tuple[int, MutableMapping[str, Any]]] = []
    for index, pal in enumerate(pals):
        if not isinstance(pal, MutableMapping):
            continue
        candidate = pal.get("pal_instance_id", pal.get("instance_id"))
        try:
            normalized = normalize_uid(candidate)
        except (TypeError, ValueError):
            continue
        if normalized == wanted:
            matches.append((index, pal))
    if len(matches) != 1:
        raise ValueError(
            f"対象パルを一意に特定できません: {wanted}（一致={len(matches)}）"
        )

    index, pal = matches[0]
    optimized, summary = optimize_passives_snapshot(
        pal,
        profile=profile,
        catalog=catalog,
    )
    pals[index] = optimized
    return result, summary


__all__ = [
    "COMBAT_CORE_PASSIVE_IDS",
    "ELEMENT_EMPEROR_PASSIVE_IDS",
    "EXACT_DUAL_ELEMENT_PASSIVE_IDS",
    "PASSIVE_PROFILES",
    "PassiveOptimizationSummary",
    "SUPPORTED_PROFILES",
    "optimize_passives_export_payload",
    "optimize_passives_snapshot",
    "resolve_passive_profile",
]
