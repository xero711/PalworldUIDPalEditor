"""Safe, catalog-driven "maximize Pal" transformations.

The GUI stages these changes in its exported JSON document.  Normal import
validation still runs before any save is written, so this helper does not
bypass ownership checks, wrapper checks, round-trip verification, backups, or
the running-server guard.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping, MutableMapping

from .config import ToolConfig
from .game_limits import (
    FRIENDSHIP_THRESHOLDS,
    calculate_pal_derived_stats,
    effective_max_level,
)
from .identifiers import normalize_uid
from .properties import WORK_SUITABILITY_ORDER


MAX_MASTERED_SKILLS = 512


@dataclass(frozen=True, slots=True)
class MaximizationResult:
    """Result metadata shown by the XAML frontend."""

    instance_id: str
    changed_fields: tuple[str, ...]
    skipped_fields: tuple[str, ...]
    learned_skill_count: int
    work_suitability_count: int
    maximized_work_suitability: bool
    derived_stats: Mapping[str, int | None]


def _active_skill_value(value: str) -> str:
    short = str(value).rsplit("::", 1)[-1]
    return f"EPalWazaID::{short}"


def _is_writable(snapshot: Mapping[str, Any], field: str) -> bool:
    readonly = snapshot.get("readonly_fields", ())
    if not isinstance(readonly, (list, tuple, set, frozenset)):
        readonly = ()
    return "*" not in readonly and field not in readonly


def _safe_universal_skill_ids(catalog: Any) -> tuple[str, ...]:
    """Return only build-audited, explicitly allowlisted generic techniques.

    The complete active-skill catalog intentionally is not used as an implicit
    allowlist.  New boss, partner, human, or internal IDs therefore remain
    excluded until a verified build manifest opts them in explicitly.
    """

    active_ids = getattr(catalog, "active_skill_ids", ())
    allowlisted = getattr(catalog, "safe_universal_active_skill_ids", ())
    if isinstance(active_ids, (str, bytes)) or isinstance(
        allowlisted, (str, bytes)
    ):
        return ()
    known = {
        str(raw_asset).rsplit("::", 1)[-1].casefold()
        for raw_asset in active_ids
        if isinstance(raw_asset, str) and raw_asset.rsplit("::", 1)[-1]
    }
    result = {
        _active_skill_value(raw_asset)
        for raw_asset in allowlisted
        if isinstance(raw_asset, str)
        and raw_asset.rsplit("::", 1)[-1].casefold() in known
    }
    return tuple(sorted(result, key=str.casefold))


def _append_unique_skill(
    target: list[str],
    identities: set[str],
    value: Any,
    *,
    preserve_spelling: bool = False,
) -> bool:
    if not isinstance(value, str) or not value:
        return False
    normalized = _active_skill_value(value)
    identity = normalized.rsplit("::", 1)[-1].casefold()
    if identity in identities:
        return False
    identities.add(identity)
    target.append(value if preserve_spelling else normalized)
    return True


def maximize_pal_snapshot(
    snapshot: Mapping[str, Any],
    *,
    config: ToolConfig,
    catalog: Any,
) -> tuple[dict[str, Any], MaximizationResult]:
    """Return a maximized copy of one exported Pal snapshot.

    Values are derived from the verified game-data catalog and configurable
    safety ceilings.  Fields that are structurally read-only are retained and
    reported instead of being invented.  Passive skills and the three equipped
    techniques are intentionally preserved because the strongest loadout is
    role-dependent.  MasteredWaza receives the audited generic techniques plus
    the selected species' legitimate learnset; internal actions stay excluded.
    """

    if not isinstance(snapshot, Mapping):
        raise ValueError("パル情報はJSONオブジェクト形式である必要があります")
    if bool(snapshot.get("readonly")) or not _is_writable(snapshot, "level"):
        raise ValueError("読取専用のパルは最強化できません")

    instance_id = normalize_uid(
        snapshot.get("pal_instance_id", snapshot.get("instance_id"))
    )
    result: dict[str, Any] = deepcopy(dict(snapshot))
    changed: list[str] = []
    skipped: list[str] = []

    def stage(field: str, value: Any, *, create: bool = False) -> None:
        if not _is_writable(snapshot, field):
            skipped.append(field)
            return
        if not create and field not in snapshot:
            skipped.append(field)
            return
        if result.get(field) != value:
            result[field] = value
            changed.append(field)

    max_level = effective_max_level(
        catalog,
        configured_max_level=config.max_level,
        configured_max_exp=config.max_exp,
    )
    max_exp = catalog.pal_total_exp(max_level)
    if not isinstance(max_exp, int) or isinstance(max_exp, bool):
        raise ValueError(f"レベル{max_level}の最大経験値を取得できません")

    stage("level", max_level)
    stage("exp", max_exp)
    for field in ("hp_iv", "melee_iv", "attack_iv", "defense_iv"):
        stage(field, min(100, config.max_iv))
    stage(
        "condensation_rank",
        min(5, config.max_condensation_rank),
        create=True,
    )
    stage(
        "work_suitability",
        {work_type: 10 for work_type in WORK_SUITABILITY_ORDER},
        create=True,
    )
    for field in ("soul_hp", "soul_attack", "soul_defense", "soul_work_speed"):
        stage(field, min(20, config.max_soul_rank), create=True)
    stage("awakening", True, create=True)
    # Rank 10 is the highest effective friendship bonus.  Values above this
    # threshold are valid storage values but do not make the Pal stronger.
    max_effective_friendship = min(
        config.max_friendship_points,
        max(points for points, rank in FRIENDSHIP_THRESHOLDS if rank >= 0),
    )
    current_friendship = snapshot.get("friendship_points")
    if (
        isinstance(current_friendship, int)
        and not isinstance(current_friendship, bool)
        and current_friendship >= max_effective_friendship
    ):
        # Values above rank 10 are legal storage values seen in live 1.0 saves.
        # They confer no additional known combat bonus, but maxing must never
        # reduce an existing legitimate value merely to canonicalise it.
        pass
    else:
        stage("friendship_points", max_effective_friendship, create=True)

    # Add the audited generic technique set and this species' legitimate
    # learnset while preserving already learned future or special IDs exactly.
    # Existing equipped-only values stay untouched in EquipWaza, but are not
    # invented in MasteredWaza unless this CharacterID's compatibility set
    # proves they are usable. The catalog also contains partner, human, boss
    # and internal actions; those are deliberately excluded from the generic
    # set.
    character_id = str(result.get("character_id", ""))
    # Reuse the same build-audited compatibility contract as the GUI and JSON
    # importer.  Besides preventing boss/human/internal actions from leaking
    # into ordinary Pals, this also canonicalises save spellings such as
    # ``BOSS_Anubis`` to the PAK row ``Boss_Anubis`` before resolving its
    # species-exclusive techniques.
    compatibility = getattr(catalog, "active_skill_ids_for_character", None)
    if callable(compatibility):
        candidates = sorted(compatibility(character_id), key=str.casefold)
    else:  # Compatibility for deliberately tiny third-party test doubles.
        candidates = list(_safe_universal_skill_ids(catalog))
        for item in catalog.learnset(character_id):
            if isinstance(item, Mapping):
                value = item.get("WazaID")
                if isinstance(value, str) and value:
                    candidates.append(value)
    candidate_identities = {
        str(value).rsplit("::", 1)[-1].casefold()
        for value in candidates
        if isinstance(value, str) and value
    }

    mastered: list[str] = []
    learned_values: set[str] = set()
    for value in result.get("mastered_skills", ()):
        _append_unique_skill(
            mastered,
            learned_values,
            value,
            preserve_spelling=True,
        )
    for value in result.get("active_skills", ()):
        if (
            isinstance(value, str)
            and value.rsplit("::", 1)[-1].casefold() in candidate_identities
        ):
            _append_unique_skill(mastered, learned_values, value)
    capacity_exhausted = False
    for value in candidates:
        if len(mastered) >= MAX_MASTERED_SKILLS:
            capacity_exhausted = True
            break
        _append_unique_skill(mastered, learned_values, value)
    if len(mastered) <= MAX_MASTERED_SKILLS:
        stage("mastered_skills", mastered, create=True)
    else:  # Preserve an oversized future/legacy list instead of truncating it.
        skipped.append("mastered_skills")
    if capacity_exhausted:
        skipped.append("mastered_skills_limit")

    # Set current HP to the exact game-derived maximum only when every input is
    # known.  Unknown future passive data makes the calculation intentionally
    # fail closed; the existing current HP is then preserved.
    derived_stats = calculate_pal_derived_stats(result, catalog)
    if _is_writable(snapshot, "hp") and "hp" in snapshot:
        calculated = derived_stats.get("max_hp")
        if isinstance(calculated, int) and not isinstance(calculated, bool):
            stage("hp", min(calculated, config.max_hp))
        else:
            skipped.append("hp")

    final_work = result.get("work_suitability", {})
    work_suitability_count = (
        sum(
            int(final_work.get(work_type) == 10)
            for work_type in WORK_SUITABILITY_ORDER
        )
        if isinstance(final_work, Mapping)
        else 0
    )

    return result, MaximizationResult(
        instance_id=instance_id,
        changed_fields=tuple(dict.fromkeys(changed)),
        skipped_fields=tuple(dict.fromkeys(skipped)),
        learned_skill_count=len(mastered),
        work_suitability_count=work_suitability_count,
        maximized_work_suitability=(
            work_suitability_count == len(WORK_SUITABILITY_ORDER)
        ),
        derived_stats={
            field: value if isinstance(value, int) and not isinstance(value, bool) else None
            for field, value in derived_stats.items()
            if field in {"max_hp", "attack", "defense", "work_speed"}
        },
    )


def maximize_export_payload(
    payload: Mapping[str, Any],
    instance_id: Any,
    *,
    config: ToolConfig,
    catalog: Any,
) -> tuple[dict[str, Any], MaximizationResult]:
    """Maximize one Pal in an exported session JSON document."""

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
    maximized, summary = maximize_pal_snapshot(
        pal,
        config=config,
        catalog=catalog,
    )
    pals[index] = maximized
    return result, summary


__all__ = [
    "MaximizationResult",
    "maximize_export_payload",
    "maximize_pal_snapshot",
]
