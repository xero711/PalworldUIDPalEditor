"""Validated JSON snapshots and in-place Pal edits.

Only semantic values are exposed to JSON.  Mutations are applied back through
the existing decoded GVAS wrappers, preserving their property types and all
unknown sibling data.  A deep-copy preflight makes each Pal patch atomic even
when a later field turns out to have an unexpected save layout.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .catalog import (
    GameDataCatalog,
    load_game_data_catalog,
)
from .config import ToolConfig
from .game_limits import (
    calculate_pal_derived_stats,
    effective_max_level as progression_level_cap,
    exp_bounds_for_level,
)
from .identifiers import normalize_uid, try_normalize_uid
from .properties import (
    MISSING,
    WORK_SUITABILITY_IDS,
    WORK_SUITABILITY_ORDER,
    array_values,
    character_parameter,
    fixed_point_to_units,
    get_work_suitability,
    json_safe,
    make_bool_property,
    make_byte_property,
    make_int_property,
    make_string_property,
    property_scalar,
    set_array_values,
    set_property_scalar,
    set_work_suitability,
    units_to_fixed_point,
    unreal_ticks_to_iso,
    work_suitability_structure_issues,
)


SIGNED_INT64_MAX = 9_223_372_036_854_775_807
DERIVED_READONLY_FIELDS = frozenset(
    {"max_hp", "attack", "defense", "work_speed"}
)


class PalEditError(ValueError):
    """Base class for safe, user-presentable edit failures."""


class PalValidationError(PalEditError):
    """A JSON field or decoded property is not safe to write."""


class PalReadOnlyError(PalEditError):
    """The selected record is explicitly or inferentially read-only."""


class PalOwnerMismatchError(PalEditError):
    """The record is not explicitly owned by the requested player UID."""


@dataclass(frozen=True, slots=True)
class FieldChange:
    field: str
    before: Any
    after: Any

    def to_dict(self) -> dict[str, Any]:
        return {"field": self.field, "before": self.before, "after": self.after}


@dataclass(frozen=True, slots=True)
class PalPatchResult:
    instance_id: str | None
    changes: tuple[FieldChange, ...]

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    @property
    def diff(self) -> dict[str, dict[str, Any]]:
        return {
            item.field: {"before": item.before, "after": item.after}
            for item in self.changes
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "changed": self.changed,
            "changes": [item.to_dict() for item in self.changes],
        }


@dataclass(frozen=True, slots=True)
class ImportResult:
    processed_count: int
    matched_count: int
    applied_count: int
    changed_count: int
    skipped_count: int
    results: tuple[PalPatchResult, ...]
    warnings: tuple[str, ...]

    @property
    def applied(self) -> int:
        return self.applied_count

    @property
    def changed(self) -> int:
        return self.changed_count

    @property
    def skipped(self) -> int:
        return self.skipped_count

    @property
    def changes(self) -> tuple[FieldChange, ...]:
        return tuple(change for result in self.results for change in result.changes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "processed_count": self.processed_count,
            "matched_count": self.matched_count,
            "applied_count": self.applied_count,
            "changed_count": self.changed_count,
            "skipped_count": self.skipped_count,
            "results": [result.to_dict() for result in self.results],
            "warnings": list(self.warnings),
        }


def _member(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(value, Mapping) and name in value:
            return value[name]
        try:
            candidate = getattr(value, name)
        except (AttributeError, TypeError):
            continue
        return candidate
    return default


def _looks_like_save_parameter(value: Mapping[str, Any]) -> bool:
    return any(
        key in value
        for key in (
            "CharacterID",
            "OwnerPlayerUId",
            "NickName",
            "Level",
            "SlotId",
            "Talent_HP",
        )
    )


def _save_parameter(value: Any) -> MutableMapping[str, Any]:
    direct = _member(value, "save_parameter", "parameter", default=None)
    if isinstance(direct, MutableMapping):
        return direct

    if isinstance(value, MutableMapping):
        if _looks_like_save_parameter(value):
            return value
        extracted = character_parameter(value)
        if isinstance(extracted, MutableMapping):
            return extracted

    entry = _member(value, "entry", "raw_entry", default=None)
    if isinstance(entry, dict):
        extracted = character_parameter(entry)
        if isinstance(extracted, MutableMapping):
            return extracted

    if isinstance(direct, Mapping):
        raise PalValidationError("SaveParameterは変更可能な構造ではありません")
    raise PalValidationError(
        "Expected a PalRecord, CharacterSaveParameterMap entry, or mutable SaveParameter"
    )


def _identifier(value: Any) -> str | None:
    scalar = property_scalar(value, None)
    normalized = try_normalize_uid(scalar)
    if normalized is not None:
        return normalized
    if scalar is None:
        return None
    text = str(scalar)
    return text if text else None


def _entry_instance_id(entry: Any) -> str | None:
    if not isinstance(entry, Mapping):
        return None
    key = entry.get("key")
    if not isinstance(key, Mapping):
        return _identifier(key)
    return _identifier(key.get("PalInstanceId", key.get("InstanceId")))


def _instance_id(record: Any) -> str | None:
    direct = _member(
        record,
        "pal_instance_id",
        "instance_id",
        "PalInstanceId",
        "InstanceId",
        default=None,
    )
    identifier = _identifier(direct)
    if identifier:
        return identifier
    return _entry_instance_id(_member(record, "entry", "raw_entry", default=record))


def _owner_uid(record: Any, raw: Mapping[str, Any]) -> str | None:
    direct = _member(record, "owner_uid", "owner_player_uid", default=None)
    # The live SaveParameter is the serialization source of truth.  The record
    # summary is retained as a consistency check by _authorize.
    return _identifier(raw.get("OwnerPlayerUId")) or _identifier(direct)


def _location(record: Any) -> str:
    value = _member(record, "location", "Location", default="Unknown")
    return str(value or "Unknown")


def _is_readonly(record: Any) -> bool:
    explicit = _member(record, "readonly", "read_only", "is_readonly", default=False)
    editable = _member(record, "editable", "is_editable", default=None)
    return bool(explicit) or editable is False


def _is_inferred(record: Any) -> bool:
    explicit = _member(
        record,
        "inferred",
        "is_inferred",
        "owner_inferred",
        "inferred_owner",
        default=None,
    )
    if explicit is not None:
        return bool(explicit)
    if _location(record).casefold().replace("_", "") != "baseworker":
        return False
    confidence = str(_member(record, "confidence", default="")).casefold()
    reason = str(_member(record, "match_reason", default="")).casefold()
    return _is_readonly(record) or confidence == "low" or not reason.startswith(
        "owner_uid"
    )


def _slot_details(raw: Mapping[str, Any]) -> tuple[str | None, int | None]:
    slot_id = property_scalar(raw.get("SlotId"), {})
    if not isinstance(slot_id, Mapping):
        return None, None
    container = property_scalar(slot_id.get("ContainerId"), {})
    container_id = (
        _identifier(container.get("ID")) if isinstance(container, Mapping) else None
    )
    slot_index = property_scalar(slot_id.get("SlotIndex"), None)
    if isinstance(slot_index, bool) or not isinstance(slot_index, int):
        slot_index = None
    return container_id, slot_index


def _container_and_slot(
    record: Any, raw: Mapping[str, Any]
) -> tuple[str | None, int | None]:
    raw_container, raw_slot = _slot_details(raw)
    container = _identifier(_member(record, "container_id", "ContainerId", default=None))
    slot = _member(record, "slot_index", "SlotIndex", default=None)
    if isinstance(slot, bool) or not isinstance(slot, int):
        slot = raw_slot
    return container or raw_container, slot


def _array_strings(prop: Any) -> list[str]:
    result: list[str] = []
    for item in array_values(prop):
        scalar = property_scalar(item, None)
        if scalar is not None:
            result.append(str(scalar))
    return result


def _first_existing(raw: Mapping[str, Any], names: Sequence[str]) -> str | None:
    return next((name for name in names if name in raw), None)


_RAW_KEYS: dict[str, tuple[str, ...]] = {
    "nickname": ("NickName", "Nickname"),
    "character_id": ("CharacterID",),
    "level": ("Level",),
    "exp": ("Exp",),
    "hp": ("Hp", "HP"),
    "max_hp": ("MaxHP", "MaxHp"),
    "attack": ("Attack", "ShotAttack"),
    "defense": ("Defense", "Defence"),
    "work_speed": ("WorkSpeed", "CraftSpeed"),
    "gender": ("Gender",),
    "awakening": ("bIsAwakening",),
    "friendship_points": ("FriendshipPoint",),
    "favorite_index": ("FavoriteIndex",),
    "is_rare_pal": ("IsRarePal",),
    "is_imported_character": ("bImportedCharacter",),
    "hp_iv": ("Talent_HP",),
    "melee_iv": ("Talent_Melee",),
    "attack_iv": ("Talent_Shot", "Talent_Attack"),
    "defense_iv": ("Talent_Defense", "Talent_Defence"),
    "condensation_rank": ("Rank",),
    "soul_hp": ("Rank_HP",),
    "soul_attack": ("Rank_Attack",),
    "soul_defense": ("Rank_Defence", "Rank_Defense"),
    "soul_work_speed": ("Rank_CraftSpeed", "Rank_WorkSpeed"),
}


_ARRAY_KEYS: dict[str, tuple[str, str]] = {
    "passive_skills": ("PassiveSkillList", "NameProperty"),
    "active_skills": ("EquipWaza", "EnumProperty"),
    "mastered_skills": ("MasteredWaza", "EnumProperty"),
}


def _read_hp(prop: Any) -> Any:
    if (
        isinstance(prop, Mapping)
        and prop.get("type") == "StructProperty"
        and prop.get("struct_type") == "FixedPoint64"
    ):
        return fixed_point_to_units(prop, None)
    return property_scalar(prop, None)


def _work_suitability_context(
    raw: Mapping[str, Any], catalog: GameDataCatalog
) -> tuple[dict[str, int], dict[str, int], dict[str, int], dict[str, int]]:
    added = get_work_suitability(dict(raw))
    character_id = str(property_scalar(raw.get("CharacterID"), "") or "")
    passive_ids = _array_strings(raw.get("PassiveSkillList"))
    base = catalog.base_work_suitability(character_id)
    passive = catalog.passive_work_suitability_bonus(passive_ids)
    calculated = catalog.effective_work_suitability(character_id, passive_ids, added)
    # Public JSON always has the full stable key set, even for a Pal with no
    # inherent work types and no save-stored additions.
    effective = {
        key: max(0, min(10, int(calculated.get(key, 0))))
        for key in WORK_SUITABILITY_ORDER
    }
    return added, base, passive, effective


def _work_suitability_edit_issues(raw: Mapping[str, Any]) -> tuple[str, ...]:
    """Return reasons this Pal's work ranks cannot be edited exactly."""

    # Condensation is edited independently.  It does not change the stable UI
    # contract (base + stored addition + self-passive), so valid Rank 2..5 Pals
    # are writable. Only an unknown work-array layout makes this field readonly.
    return work_suitability_structure_issues(raw)


def _read_field(
    raw: Mapping[str, Any],
    field: str,
    catalog: GameDataCatalog | None = None,
) -> Any:
    if field in _ARRAY_KEYS:
        key = _ARRAY_KEYS[field][0]
        return _array_strings(raw.get(key))
    if field == "work_suitability":
        if catalog is None:
            return get_work_suitability(dict(raw))
        return _work_suitability_context(raw, catalog)[3]
    key = _first_existing(raw, _RAW_KEYS[field])
    if key is None:
        if field == "nickname":
            return ""
        return MISSING
    if field in {"hp", "max_hp"}:
        return _read_hp(raw[key])
    return property_scalar(raw[key], None)


def _old_owner_uids(raw: Mapping[str, Any]) -> list[str]:
    result: list[str] = []
    for item in array_values(raw.get("OldOwnerPlayerUIds")):
        identifier = _identifier(item)
        if identifier and identifier not in result:
            result.append(identifier)
    return result


def _raw_field_types(raw: Mapping[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(value, Mapping) and isinstance(value.get("type"), str):
            result[str(key)] = value["type"]
        else:
            result[str(key)] = type(value).__name__
    return result


def _additional_talent_rank_values(raw: Mapping[str, Any]) -> dict[str, Any]:
    represented = {
        key
        for field in (
            "hp_iv",
            "melee_iv",
            "attack_iv",
            "defense_iv",
            "condensation_rank",
            "soul_hp",
            "soul_attack",
            "soul_defense",
            "soul_work_speed",
        )
        for key in _RAW_KEYS[field]
    }
    result: dict[str, Any] = {}
    for key, prop in raw.items():
        name = str(key)
        if name in represented or not name.startswith(("Talent", "Rank")):
            continue
        result[name] = json_safe(property_scalar(prop, None))
    return result


def snapshot_pal(
    record_or_entry: Any, catalog: GameDataCatalog | None = None
) -> dict[str, Any]:
    """Return one JSON-safe, wrapper-free Pal snapshot.

    Snake-case editable keys form the import contract.  Identity and ownership
    metadata are included for matching and are always re-checked against the
    live record before a patch is allowed.
    """

    raw = _save_parameter(record_or_entry)
    selected_catalog = catalog or load_game_data_catalog()
    instance_id = _instance_id(record_or_entry)
    owner_uid = _owner_uid(record_or_entry, raw)
    container_id, slot_index = _container_and_slot(record_or_entry, raw)
    location = _location(record_or_entry)
    # A personal-container match is valuable evidence for discovery, but the
    # writer deliberately requires an explicit OwnerPlayerUId. Reflect that
    # stricter authorization in exported/GUI state instead of enabling a form
    # that would only fail when Apply is clicked.
    readonly = (
        _is_readonly(record_or_entry)
        or _is_inferred(record_or_entry)
        or owner_uid is None
    )

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "pal_instance_id": instance_id,
        "instance_id": instance_id,
        "owner_uid": owner_uid,
        "container_id": container_id,
        "slot_index": slot_index,
        "location": location,
        "readonly": readonly,
        "inferred": _is_inferred(record_or_entry),
    }

    readonly_fields = [
        "pal_instance_id",
        "instance_id",
        "owner_uid",
        "container_id",
        "slot_index",
        "location",
        "owned_time",
        *sorted(DERIVED_READONLY_FIELDS),
    ]
    work_edit_issues = _work_suitability_edit_issues(raw)
    if work_edit_issues:
        readonly_fields.append("work_suitability")
    if readonly:
        readonly_fields.append("*")
    snapshot["readonly_fields"] = readonly_fields

    for field in (
        "nickname",
        "character_id",
        "level",
        "exp",
        "hp",
        "max_hp",
        "attack",
        "defense",
        "work_speed",
        "gender",
        "awakening",
        "friendship_points",
        "favorite_index",
        "is_rare_pal",
        "is_imported_character",
        "hp_iv",
        "melee_iv",
        "attack_iv",
        "defense_iv",
        "condensation_rank",
        "soul_hp",
        "soul_attack",
        "soul_defense",
        "soul_work_speed",
    ):
        value = _read_field(raw, field)
        if value is not MISSING:
            snapshot[field] = json_safe(value)

    for field in _ARRAY_KEYS:
        # Arrays are safe to expose even when absent; applying an unchanged
        # empty list is a semantic no-op and does not invent a wrapper.
        snapshot[field] = _read_field(raw, field)

    work_added, work_base, work_passive, work_effective = _work_suitability_context(
        raw, selected_catalog
    )
    known_added = {
        key: int(work_added.get(key, 0)) for key in WORK_SUITABILITY_ORDER
    }
    # Retain future/unknown IDs in read-only metadata for lossless diagnostics.
    work_added_metadata = {
        **known_added,
        **{
            key: rank
            for key, rank in work_added.items()
            if key not in WORK_SUITABILITY_IDS
        },
    }
    work_raw_total = {
        key: work_base.get(key, 0)
        + known_added.get(key, 0)
        + work_passive.get(key, 0)
        for key in WORK_SUITABILITY_ORDER
    }
    # This public field is the effective editable value. The save itself stores
    # only additions, retained below as read-only metadata.
    snapshot["work_suitability"] = work_effective

    owned_time = property_scalar(raw.get("OwnedTime"), MISSING)
    owned_snapshot: dict[str, Any] | None = None
    if owned_time is not MISSING:
        owned_snapshot = {
            "ticks": json_safe(owned_time),
            "iso": unreal_ticks_to_iso(owned_time),
        }
        snapshot["owned_time"] = owned_snapshot

    snapshot["readonly_metadata"] = {
        "source_path": _member(record_or_entry, "source_path", default=None),
        "match_reason": _member(record_or_entry, "match_reason", default=None),
        "confidence": _member(record_or_entry, "confidence", default=None),
        "character_entry_indexes": list(
            _member(record_or_entry, "character_entry_indexes", default=()) or ()
        ),
        "reference_warnings": list(
            _member(record_or_entry, "reference_warnings", default=()) or ()
        ),
        "guild_id": _identifier(_member(record_or_entry, "guild_id", default=None)),
        "base_camp_id": _identifier(
            _member(record_or_entry, "base_camp_id", default=None)
        ),
        "owner_player_uid": _identifier(raw.get("OwnerPlayerUId")),
        "old_owner_uids": _old_owner_uids(raw),
        "owned_time": owned_snapshot,
        "additional_talent_rank_values": _additional_talent_rank_values(raw),
        "work_suitability_base_ranks": work_base,
        "work_suitability_added_ranks": work_added_metadata,
        "work_suitability_passive_bonus": {
            key: int(work_passive.get(key, 0)) for key in WORK_SUITABILITY_ORDER
        },
        "work_suitability_raw_total": work_raw_total,
        "work_suitability_overflow": {
            key: rank - 10 for key, rank in work_raw_total.items() if rank > 10
        },
        "work_suitability_exact": not work_edit_issues,
        "work_suitability_edit_issues": list(work_edit_issues),
        "raw_field_types": _raw_field_types(raw),
    }
    return json_safe(snapshot)


def snapshot_pals(
    records: Iterable[Any], catalog: GameDataCatalog | None = None
) -> list[dict[str, Any]]:
    selected_catalog = catalog or load_game_data_catalog()
    return [snapshot_pal(record, selected_catalog) for record in records]


def _normalized_key(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


_ALIASES: dict[str, str] = {}


def _register(field: str, *aliases: str) -> None:
    for value in (field, *aliases):
        _ALIASES[_normalized_key(value)] = field


_register("nickname", "NickName", "nick_name", "pal_name")
_register("character_id", "CharacterID", "character", "pal_id")
_register("level", "Level")
_register("exp", "Exp", "experience")
_register("hp", "HP", "Hp", "current_hp")
_register("max_hp", "MaxHP", "MaxHp")
_register("attack", "Attack", "attack_power")
_register("defense", "Defense", "Defence", "defense_power")
_register("work_speed", "WorkSpeed", "CraftSpeed")
_register("passive_skills", "PassiveSkillList", "passive", "passives")
_register("active_skills", "EquipWaza", "active", "active_skill_list")
_register("mastered_skills", "MasteredWaza", "mastered", "learned_skills")
_register("gender", "Gender")
_register("awakening", "bIsAwakening", "awakened", "is_awakening")
_register("friendship_points", "FriendshipPoint", "friendship", "trust_points")
_register("favorite_index", "FavoriteIndex", "favorite", "lock_index")
_register("is_rare_pal", "IsRarePal", "lucky", "is_lucky")
_register(
    "is_imported_character",
    "bImportedCharacter",
    "imported_character",
    "dna_imported",
)
_register("hp_iv", "Talent_HP", "iv_hp")
_register("melee_iv", "Talent_Melee", "iv_melee")
_register("attack_iv", "Talent_Shot", "Talent_Attack", "iv_attack")
_register("defense_iv", "Talent_Defense", "Talent_Defence", "iv_defense")
_register("condensation_rank", "Rank", "rank", "condense_rank")
_register("soul_hp", "Rank_HP")
_register("soul_attack", "Rank_Attack")
_register("soul_defense", "Rank_Defense", "Rank_Defence")
_register("soul_work_speed", "Rank_CraftSpeed", "Rank_WorkSpeed")
_register("work_suitability", "WorkSuitability", "base_work_suitability")


_METADATA_KEYS = {
    _normalized_key(name)
    for name in (
        "schema_version",
        "pal_instance_id",
        "PalInstanceId",
        "instance_id",
        "InstanceId",
        "owner_uid",
        "OwnerPlayerUId",
        "container_id",
        "ContainerId",
        "slot_index",
        "SlotIndex",
        "location",
        "readonly",
        "read_only",
        "inferred",
        "readonly_metadata",
        "readonly_fields",
        "source_path",
        "match_reason",
        "confidence",
        "guild_id",
        "base_camp_id",
        "old_owner_uids",
        "owned_time",
        "catalog_metadata",
    )
}


def _put_patch(result: dict[str, Any], field: str, value: Any) -> None:
    if field in result and result[field] != value:
        raise PalValidationError(f"{field}に競合する値が複数指定されています")
    result[field] = value


def _expand_group(result: dict[str, Any], name: str, value: Any) -> bool:
    normalized = _normalized_key(name)
    if normalized in {"iv", "ivs", "talent", "talents"}:
        if not isinstance(value, Mapping):
            raise PalValidationError(f"{name}はJSONオブジェクト形式で指定してください")
        aliases = {
            "hp": "hp_iv",
            "talenthp": "hp_iv",
            "melee": "melee_iv",
            "talentmelee": "melee_iv",
            "attack": "attack_iv",
            "shot": "attack_iv",
            "talentshot": "attack_iv",
            "defense": "defense_iv",
            "defence": "defense_iv",
            "talentdefense": "defense_iv",
        }
        for key, item in value.items():
            target = aliases.get(_normalized_key(str(key)))
            if target is None:
                raise PalValidationError(f"不明な個体値／才能項目です: {key}")
            _put_patch(result, target, item)
        return True
    if normalized in {"soul", "souls", "rankvalues"}:
        if not isinstance(value, Mapping):
            raise PalValidationError(f"{name}はJSONオブジェクト形式で指定してください")
        aliases = {
            "hp": "soul_hp",
            "rankhp": "soul_hp",
            "attack": "soul_attack",
            "rankattack": "soul_attack",
            "defense": "soul_defense",
            "defence": "soul_defense",
            "rankdefense": "soul_defense",
            "rankdefence": "soul_defense",
            "workspeed": "soul_work_speed",
            "craftspeed": "soul_work_speed",
            "rankcraftspeed": "soul_work_speed",
        }
        for key, item in value.items():
            target = aliases.get(_normalized_key(str(key)))
            if target is None:
                raise PalValidationError(f"不明なソウル／ランク項目です: {key}")
            _put_patch(result, target, item)
        return True
    return False


def _extract_patch(patch: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    containers: list[Mapping[str, Any]] = [patch]
    fields = patch.get("fields")
    if fields is not None:
        if not isinstance(fields, Mapping):
            raise PalValidationError("fieldsはJSONオブジェクト形式で指定してください")
        containers.append(fields)

    for container in containers:
        for key, value in container.items():
            name = str(key)
            if container is patch and name == "fields":
                continue
            if _expand_group(result, name, value):
                continue
            normalized = _normalized_key(name)
            field = _ALIASES.get(normalized)
            if field is not None:
                _put_patch(result, field, value)
                continue
            if normalized in _METADATA_KEYS:
                continue
            raise PalValidationError(f"不明または読取専用のJSON項目です: {name}")
    return result


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PalValidationError(f"{field}は整数で指定してください")
    if not minimum <= value <= maximum:
        raise PalValidationError(
            f"{field}は{minimum}～{maximum}の範囲で指定してください。入力値: {value}"
        )
    return value


def _nonnegative_number(value: Any, field: str, maximum: int) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PalValidationError(f"{field}は数値で指定してください")
    if value < 0 or value > maximum:
        raise PalValidationError(f"{field}は0～{maximum}の範囲で指定してください")
    if isinstance(value, float) and (value != value or value in (float("inf"), -float("inf"))):
        raise PalValidationError(f"{field}は有限の数値で指定してください")
    return value


def _string(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise PalValidationError(f"{field}は文字列で指定してください")
    if "\x00" in value:
        raise PalValidationError(f"{field}にNUL文字は使用できません")
    if not allow_empty and not value:
        raise PalValidationError(f"{field}は空欄にできません")
    return value


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise PalValidationError(f"{field}はJSONの真偽値で指定してください")
    return value


def _skill_list(
    value: Any,
    field: str,
    maximum: int | None,
    *,
    existing: Any = MISSING,
) -> list[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise PalValidationError(f"{field}はJSON配列で指定してください")
    if maximum is not None and len(value) > maximum:
        raise PalValidationError(f"{field}は最大{maximum}件まで指定できます")
    skills = [_string(item, field) for item in value]
    if len(skills) > 512:
        existing_values = (
            list(existing)
            if isinstance(existing, Sequence)
            and not isinstance(existing, (str, bytes, bytearray))
            else None
        )
        if field == "mastered_skills" and existing_values == skills:
            # Future/legacy saves can already exceed this editor's creation
            # ceiling. Preserve an exact no-op list, but never permit adding,
            # removing or normalising entries while it remains oversized.
            return skills
        raise PalValidationError(f"{field}の件数が多すぎます（上限512件）")
    labels = {
        "passive_skills": "パッシブスキル",
        "active_skills": "装備中のアクティブスキル",
        "mastered_skills": "習得済みアクティブスキル",
    }
    seen: set[str] = set()
    for skill in skills:
        # EnumProperty values can be written either as ``FireBall`` or as
        # ``EPalWazaID::FireBall`` in hand-edited JSON.  Palworld treats both
        # spellings as the same ID, so compare their namespace-free identity.
        identity = skill.rsplit("::", 1)[-1].casefold()
        if identity in seen:
            label = labels.get(field, field)
            raise PalValidationError(
                f'{label}に同じスキルID「{skill.rsplit("::", 1)[-1]}」が'
                "重複しています。重複を削除してください。"
            )
        seen.add(identity)
    return skills


def _normalize_active_id(value: str) -> str:
    if "::" in value:
        prefix, short = value.rsplit("::", 1)
        if prefix != "EPalWazaID":
            raise PalValidationError(
                f"未対応のアクティブスキルenum名前空間です: {value}"
            )
        return f"EPalWazaID::{short}"
    return f"EPalWazaID::{value}"


def _validated_skill_values(
    skills: Sequence[str],
    *,
    field: str,
    character_id: str,
    current_raw: Mapping[str, Any] | None,
    catalog: GameDataCatalog,
    allow_unknown: bool,
) -> list[str]:
    """Validate skills while preserving restricted IDs already in the save.

    A future game build can add an ID before this tool's catalog is updated.
    Editing a different skill must not make that existing value impossible to
    save, nor silently rewrite its spelling or namespace. The same rule is
    applied to a catalog-known skill that is not compatible with the projected
    CharacterID: an existing occurrence can be retained exactly, but another
    occurrence cannot be introduced. New unknown values remain blocked unless
    the explicit advanced setting allows them; that setting never makes a
    known, incompatible skill selectable.
    """

    passive = field == "passive_skills"
    is_known = catalog.is_known_passive if passive else catalog.is_known_active
    normalize = (lambda value: value.rsplit("::", 1)[-1]) if passive else _normalize_active_id
    if passive:
        allowed_values = catalog.passive_skill_ids_for_character(character_id)
    else:
        allowed_values = catalog.active_skill_ids_for_character(character_id)
    allowed_identities = {
        str(value).rsplit("::", 1)[-1].casefold()
        for value in allowed_values
        if isinstance(value, str) and value
    }
    current_values = (
        _read_field(current_raw, field, catalog)
        if current_raw is not None
        else []
    )
    preservation_pool: dict[str, deque[str]] = defaultdict(deque)
    if isinstance(current_values, Sequence) and not isinstance(
        current_values, (str, bytes, bytearray)
    ):
        for existing in current_values:
            existing_text = str(existing)
            identity = existing_text.rsplit("::", 1)[-1].casefold()
            if not is_known(existing_text) or identity not in allowed_identities:
                preservation_pool[identity].append(
                    existing_text
                )

    result: list[str] = []
    for skill in skills:
        identity = skill.rsplit("::", 1)[-1].casefold()
        known = is_known(skill)
        if known and identity in allowed_identities:
            result.append(normalize(skill))
            continue
        if preservation_pool[identity]:
            # Keep the exact serialized value from the source save.
            result.append(preservation_pool[identity].popleft())
            continue
        if not known and allow_unknown:
            result.append(normalize(skill))
            continue
        category = "パッシブ" if passive else "アクティブ"
        if known:
            species = character_id or "（CharacterID不明）"
            raise PalValidationError(
                f"{category}スキルID「{skill.rsplit('::', 1)[-1]}」は"
                f"{species}で使用可能と確認できません"
            )
        raise PalValidationError(f"不明な{category}スキルIDです: {skill}")
    return result


def _active_skill_identity(value: Any) -> str:
    """Return the enum-independent identity used for non-destructive merging."""

    return str(value).rsplit("::", 1)[-1].casefold()


def _merge_new_equipped_skills_into_mastered(
    values: MutableMapping[str, Any],
    current_raw: Mapping[str, Any] | None,
    catalog: GameDataCatalog,
) -> None:
    """Teach only known skills newly added to ``EquipWaza`` by this patch.

    Palworld normally records a newly equipped technique in ``MasteredWaza``
    as well. Existing saves are not always internally consistent, however:
    innate, boss, or future-version techniques can already be equipped without
    a matching mastered entry. Treating every equipped technique as mastered
    would therefore rewrite unrelated source data. Compare the requested list
    with the source list and merge only catalog-known additions made by the
    current patch.

    An explicitly supplied ``mastered_skills`` list remains authoritative for
    its order and removals; required newly equipped skills are appended to it.
    Unknown additions are intentionally left alone even when advanced mode
    allows them in ``EquipWaza``.
    """

    requested_equipped = values.get("active_skills")
    if not isinstance(requested_equipped, Sequence) or isinstance(
        requested_equipped, (str, bytes, bytearray)
    ):
        return

    source = current_raw or {}
    existing_equipped = _read_field(source, "active_skills", catalog)
    existing_identities = {
        _active_skill_identity(skill)
        for skill in existing_equipped
        if isinstance(skill, str)
    }

    additions: list[str] = []
    seen_additions: set[str] = set()
    for skill in requested_equipped:
        identity = _active_skill_identity(skill)
        if identity in existing_identities or identity in seen_additions:
            continue
        seen_additions.add(identity)
        if catalog.is_known_active(str(skill)):
            additions.append(str(skill))
    if not additions:
        return

    mastered_source = (
        values["mastered_skills"]
        if "mastered_skills" in values
        else _read_field(source, "mastered_skills", catalog)
    )
    mastered = list(mastered_source)
    mastered_identities = {_active_skill_identity(skill) for skill in mastered}
    changed = False
    for skill in additions:
        identity = _active_skill_identity(skill)
        if identity in mastered_identities:
            continue
        mastered.append(skill)
        mastered_identities.add(identity)
        changed = True

    if changed:
        if len(mastered) > 512:
            raise PalValidationError(
                "mastered_skillsの件数が多すぎます（上限512件）"
            )
        values["mastered_skills"] = mastered


_DERIVED_STATE_FIELDS = (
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
)

# Changes to any of these inputs can lower maximum HP even when ``hp`` itself
# is not present in the patch.  The projected record must therefore be checked
# as a whole; validating only an explicitly edited HP would allow a level or
# species change to leave current HP above the game's new maximum.
_MAX_HP_INPUT_FIELDS = frozenset(
    {
        "character_id",
        "level",
        "hp_iv",
        "condensation_rank",
        "soul_hp",
        "friendship_points",
        "awakening",
        "passive_skills",
    }
)


def _projected_pal_state(
    current_raw: Mapping[str, Any] | None,
    values: Mapping[str, Any],
    catalog: GameDataCatalog,
) -> dict[str, Any]:
    """Build the wrapper-free formula inputs after applying this patch."""

    state: dict[str, Any] = {}
    source = current_raw or {}
    for field in _DERIVED_STATE_FIELDS:
        value = _read_field(source, field, catalog)
        if value is not MISSING:
            state[field] = value
    for field in _DERIVED_STATE_FIELDS:
        if field in values:
            state[field] = values[field]
    return state


def _unchanged_numeric(
    current_raw: Mapping[str, Any] | None,
    field: str,
    requested: Any,
    catalog: GameDataCatalog,
) -> bool:
    if current_raw is None:
        return False
    current = _read_field(current_raw, field, catalog)
    return (
        current is not MISSING
        and not isinstance(current, bool)
        and isinstance(current, (int, float))
        and requested == current
    )


def _validate_patch_values(
    values: Mapping[str, Any],
    config: ToolConfig,
    catalog: GameDataCatalog,
    current_raw: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    config.validate()
    catalog_max_level = getattr(catalog, "max_level", None)
    effective_max_level = config.max_level
    if isinstance(catalog_max_level, int) and not isinstance(catalog_max_level, bool):
        effective_max_level = min(effective_max_level, catalog_max_level)
    catalog_max_exp = getattr(catalog, "max_pal_exp", None)
    effective_max_exp = config.max_exp
    if isinstance(catalog_max_exp, int) and not isinstance(catalog_max_exp, bool):
        effective_max_exp = min(effective_max_exp, catalog_max_exp)
    progression = getattr(catalog, "pal_exp_totals", None)
    if isinstance(progression, Mapping) and progression:
        try:
            effective_max_level = progression_level_cap(
                catalog,
                configured_max_level=effective_max_level,
                configured_max_exp=effective_max_exp,
            )
        except ValueError as exc:
            raise PalValidationError(str(exc)) from exc

    # Skill compatibility must be checked against the species after this
    # whole patch is applied, regardless of JSON key order. Validate a
    # requested CharacterID up front so an active_skills key that happens to
    # precede it cannot accidentally use the source species.
    validated_character_id: str | None = None
    if "character_id" in values:
        validated_character_id = _string(values["character_id"], "character_id")
        if (
            not config.allow_unknown_character_ids
            and not catalog.is_known_character(validated_character_id)
        ):
            raise PalValidationError(
                f"不明なキャラクターIDです: {validated_character_id}"
            )
    source_character_id = (
        _read_field(current_raw, "character_id", catalog)
        if current_raw is not None
        else MISSING
    )
    projected_character_id = (
        validated_character_id
        if validated_character_id is not None
        else (
            str(source_character_id)
            if source_character_id is not MISSING and source_character_id is not None
            else ""
        )
    )

    result: dict[str, Any] = {}
    for field, value in values.items():
        if field == "nickname":
            result[field] = _string(value, field, allow_empty=True)
        elif field == "character_id":
            # Prevalidated above so skill fields always use the projected ID.
            assert validated_character_id is not None
            result[field] = validated_character_id
        elif field == "level":
            if _unchanged_numeric(current_raw, field, value, catalog):
                result[field] = value
            else:
                result[field] = _integer(value, field, 1, effective_max_level)
        elif field == "exp":
            if _unchanged_numeric(current_raw, field, value, catalog):
                result[field] = value
            else:
                result[field] = _integer(value, field, 0, effective_max_exp)
        elif field == "hp":
            if _unchanged_numeric(current_raw, field, value, catalog):
                result[field] = value
            else:
                result[field] = _nonnegative_number(value, field, config.max_hp)
            # Validate FixedPoint64 precision/capacity before touching a wrapper.
            try:
                units_to_fixed_point(result[field])
            except (TypeError, ValueError) as exc:
                raise PalValidationError(str(exc)) from exc
        elif field in DERIVED_READONLY_FIELDS:
            current = (
                _read_field(current_raw, field, catalog)
                if current_raw is not None
                else MISSING
            )
            if current is not MISSING and value == current:
                # Full JSON round-trips may include an unchanged legacy
                # wrapper. Preserve it, but never claim the game will honor a
                # new direct derived-stat value.
                result[field] = value
            else:
                raise PalValidationError(
                    f"{field}はPalworld 1.0のゲーム計算値で直接編集できません。"
                    "レベル、個体値、ソウル、濃縮、親密度、覚醒、または"
                    "パッシブを変更してください"
                )
        elif field == "passive_skills":
            skills = _skill_list(value, field, 4)
            result[field] = _validated_skill_values(
                skills,
                field=field,
                character_id=projected_character_id,
                current_raw=current_raw,
                catalog=catalog,
                allow_unknown=config.allow_unknown_passive_skills,
            )
        elif field in {"active_skills", "mastered_skills"}:
            existing_skills = (
                _read_field(current_raw, field, catalog)
                if current_raw is not None
                else MISSING
            )
            skills = _skill_list(
                value,
                field,
                3 if field == "active_skills" else None,
                existing=existing_skills,
            )
            result[field] = _validated_skill_values(
                skills,
                field=field,
                character_id=projected_character_id,
                current_raw=current_raw,
                catalog=catalog,
                allow_unknown=config.allow_unknown_active_skills,
            )
        elif field == "gender":
            gender = _string(value, field)
            short = gender.rsplit("::", 1)[-1].casefold()
            if short not in {"male", "female"}:
                raise PalValidationError("genderはMaleまたはFemaleを指定してください")
            result[field] = (
                "EPalGenderType::Male" if short == "male" else "EPalGenderType::Female"
            )
        elif field in {"awakening", "is_rare_pal", "is_imported_character"}:
            source_wrapper_missing = (
                current_raw is not None
                and _first_existing(current_raw, _RAW_KEYS[field]) is None
            )
            if (
                field in _OPTIONAL_FALSE_BOOLEAN_FIELDS
                and value is None
                and source_wrapper_missing
            ):
                # Some complete UI payloads explicitly use null to retain an
                # absent optional BoolProperty.  It is a no-op only when the
                # source wrapper is genuinely absent; null against an existing
                # wrapper remains invalid and is rejected by _boolean below.
                continue
            boolean = _boolean(value, field)
            current = (
                _read_field(current_raw, field, catalog)
                if current_raw is not None
                else MISSING
            )
            if (
                field in _OPTIONAL_FALSE_BOOLEAN_FIELDS
                and boolean is False
                and (current is MISSING or current is None)
            ):
                # Missing/null optional BoolProperty means false in Palworld.
                # Preserve that representation instead of inventing a wrapper.
                continue
            result[field] = boolean
        elif field == "friendship_points":
            if isinstance(value, bool) or not isinstance(value, int):
                raise PalValidationError(f"{field}は整数で指定してください")
            current = (
                _read_field(current_raw, field, catalog)
                if current_raw is not None
                else MISSING
            )
            if (
                current is not MISSING
                and type(current) is int
                and value == current
            ):
                # Preserve any valid existing wrapper value byte-for-byte,
                # including legacy/future Int64 or UInt64 values above the
                # ceiling.  Only a newly changed value is capped.
                result[field] = value
            else:
                result[field] = _integer(
                    value, field, 0, config.max_friendship_points
                )
        elif field == "favorite_index":
            result[field] = _integer(value, field, 0, 3)
        elif field in {"hp_iv", "melee_iv", "attack_iv", "defense_iv"}:
            result[field] = _integer(value, field, 0, min(100, config.max_iv))
        elif field == "condensation_rank":
            result[field] = _integer(
                value, field, 1, min(5, config.max_condensation_rank)
            )
        elif field in {"soul_hp", "soul_attack", "soul_defense", "soul_work_speed"}:
            # Palworld 1.0 stores Soul ranks in a byte but the gameplay system
            # has exactly 20 effective reinforcement steps.  A permissive
            # custom config must never bypass that build-derived ceiling.
            result[field] = _integer(value, field, 0, min(20, config.max_soul_rank))
        elif field == "work_suitability":
            if not isinstance(value, Mapping):
                raise PalValidationError(
                    "work_suitabilityはJSONオブジェクト形式で指定してください"
                )
            updates: dict[str, int] = {}
            for work_type, rank in value.items():
                work_name = _string(str(work_type), "work_suitability key")
                if work_name not in WORK_SUITABILITY_IDS:
                    raise PalValidationError(
                        f"不明なwork_suitabilityキーです: {work_name}"
                    )
                updates[work_name] = _integer(
                    rank,
                    f"work_suitability.{work_name}",
                    0,
                    10,
                )
            result[field] = updates
        else:  # pragma: no cover - guarded by _extract_patch
            raise PalValidationError(f"未対応の項目です: {field}")
    _merge_new_equipped_skills_into_mastered(result, current_raw, catalog)

    if isinstance(progression, Mapping) and progression:
        current_level = (
            _read_field(current_raw, "level", catalog)
            if current_raw is not None
            else MISSING
        )
        current_exp = (
            _read_field(current_raw, "exp", catalog)
            if current_raw is not None
            else MISSING
        )
        level_changed = "level" in result and result["level"] != current_level
        exp_changed = "exp" in result and result["exp"] != current_exp
        if level_changed or exp_changed:
            projected_level = result.get("level", current_level)
            if (
                isinstance(projected_level, bool)
                or not isinstance(projected_level, int)
            ):
                raise PalValidationError(
                    "Palworld 1.0の経験値を検証するにはlevelが必要です"
                )
            # The GUI imports a complete Pal snapshot, so an untouched EXP is
            # still present in ``values``.  Treat that unchanged round-trip
            # value like an omitted EXP when the level changes; otherwise the
            # whole Pal would be skipped because its old EXP belongs to the
            # previous level.  A genuinely edited (and inconsistent) EXP is
            # still rejected below.
            if level_changed and not exp_changed:
                threshold = getattr(catalog, "pal_total_exp", lambda _level: None)(
                    projected_level
                )
                if not isinstance(threshold, int) or isinstance(threshold, bool):
                    raise PalValidationError(
                        f"レベル{projected_level}の必要経験値を取得できません"
                    )
                if threshold > effective_max_exp:
                    raise PalValidationError(
                        f"レベル{projected_level}には経験値{threshold}が必要ですが、"
                        f"設定上限max_exp={effective_max_exp}を超えています"
                    )
                result["exp"] = threshold
            projected_exp = result.get("exp", current_exp)
            if isinstance(projected_exp, bool) or not isinstance(projected_exp, int):
                raise PalValidationError(
                    "Palworld 1.0の進行度を検証するにはexpが必要です"
                )
            try:
                exp_minimum, exp_maximum = exp_bounds_for_level(
                    projected_level,
                    catalog,
                    max_level=(
                        catalog_max_level
                        if isinstance(catalog_max_level, int)
                        and not isinstance(catalog_max_level, bool)
                        else None
                    ),
                )
            except ValueError as exc:
                raise PalValidationError(str(exc)) from exc
            if not exp_minimum <= projected_exp <= exp_maximum:
                raise PalValidationError(
                    f"このPalworldビルドでは、レベル{projected_level}のexpを"
                    f"{exp_minimum}～{exp_maximum}の範囲で指定してください"
                )

    current_hp = (
        _read_field(current_raw, "hp", catalog)
        if current_raw is not None
        else MISSING
    )
    hp_changed = "hp" in result and result["hp"] != current_hp
    max_hp_inputs_changed = any(
        field in result
        and result[field]
        != (
            _read_field(current_raw, field, catalog)
            if current_raw is not None
            else MISSING
        )
        for field in _MAX_HP_INPUT_FIELDS
    )
    changed_max_hp_inputs = {
        field
        for field in _MAX_HP_INPUT_FIELDS
        if field in result
        and result[field]
        != (
            _read_field(current_raw, field, catalog)
            if current_raw is not None
            else MISSING
        )
    }
    projected_hp = result.get("hp", current_hp)
    if (hp_changed or max_hp_inputs_changed) and projected_hp is not MISSING:
        state = _projected_pal_state(current_raw, result, catalog)
        if state.get("character_id") is not None:
            calculated = calculate_pal_derived_stats(state, catalog).get("max_hp")
            if not isinstance(calculated, int) or isinstance(calculated, bool):
                projected_passives = state.get("passive_skills", ())
                has_unknown_passive = (
                    isinstance(projected_passives, Sequence)
                    and not isinstance(projected_passives, (str, bytes, bytearray))
                    and any(
                        not catalog.is_known_passive(str(skill))
                        for skill in projected_passives
                    )
                )
                # Existing future IDs must remain editable, and advanced mode
                # explicitly permits adding one.  If only that uncertain list
                # changed, preserve current HP untouched; a direct HP edit or
                # any other max-HP input still fails closed.
                tolerate_unknown_passive = (
                    not hp_changed
                    and changed_max_hp_inputs == {"passive_skills"}
                    and has_unknown_passive
                )
                if tolerate_unknown_passive:
                    return result
                raise PalValidationError(
                    "このパルのゲーム計算上の最大HPを安全に確定できないため、"
                    "hpは読取専用です"
                )
            try:
                requested_hp = Decimal(str(projected_hp))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise PalValidationError("hpは有限の数値で指定してください") from exc
            if requested_hp > Decimal(calculated):
                raise PalValidationError(
                    f"変更後の現在HP（{projected_hp}）がゲーム計算上の最大HP"
                    f"（{calculated}）を超えます。同じ編集でhpを{calculated}以下に"
                    "してください"
                )
    return result


_ALLOWED_PROPERTY_TYPES: dict[str, set[str]] = {
    "nickname": {"StrProperty", "NameProperty"},
    "character_id": {"NameProperty", "StrProperty"},
    "level": {"ByteProperty", "IntProperty", "Int64Property", "UInt64Property"},
    "exp": {"IntProperty", "Int64Property", "UInt64Property"},
    "gender": {"EnumProperty", "ByteProperty"},
    "awakening": {"BoolProperty"},
    "friendship_points": {"IntProperty", "Int64Property", "UInt64Property"},
    "favorite_index": {"ByteProperty", "IntProperty"},
    "is_rare_pal": {"BoolProperty"},
    "is_imported_character": {"BoolProperty"},
    "hp_iv": {"ByteProperty", "IntProperty"},
    "melee_iv": {"ByteProperty", "IntProperty"},
    "attack_iv": {"ByteProperty", "IntProperty"},
    "defense_iv": {"ByteProperty", "IntProperty"},
    "condensation_rank": {"ByteProperty", "IntProperty"},
    "soul_hp": {"ByteProperty", "IntProperty"},
    "soul_attack": {"ByteProperty", "IntProperty"},
    "soul_defense": {"ByteProperty", "IntProperty"},
    "soul_work_speed": {"ByteProperty", "IntProperty"},
    "max_hp": {"ByteProperty", "IntProperty", "Int64Property", "UInt64Property", "FloatProperty", "DoubleProperty"},
    "attack": {"ByteProperty", "IntProperty", "Int64Property", "UInt64Property", "FloatProperty", "DoubleProperty"},
    "defense": {"ByteProperty", "IntProperty", "Int64Property", "UInt64Property", "FloatProperty", "DoubleProperty"},
    "work_speed": {"ByteProperty", "IntProperty", "Int64Property", "UInt64Property", "FloatProperty", "DoubleProperty"},
}


_CREATABLE_SCALARS = {
    "nickname",
    "condensation_rank",
    "soul_hp",
    "soul_attack",
    "soul_defense",
    "soul_work_speed",
    # Palworld 1.0 stores Awakening as an optional BoolProperty.  The official
    # game UI and the upstream 1.0 editor create this exact wrapper when a Pal
    # is awakened, so creating it here is intentional and format-stable.
    "awakening",
    "friendship_points",
}


# These optional BoolProperties have a gameplay default of false when their
# wrapper is absent.  A complete GUI snapshot can therefore contain ``false``
# or an explicit ``null`` absence marker even though the source save has no
# property at all.  Treat those exact cases as semantic no-ops: creating an
# explicit false wrapper would turn an untouched Pal into a changed Pal and
# could unnecessarily trigger derived-stat safety validation.  True remains
# an intentional, format-stable creation below.
_OPTIONAL_FALSE_BOOLEAN_FIELDS = frozenset({"awakening"})


def _make_scalar(field: str, value: Any) -> dict[str, Any]:
    if field == "nickname":
        return make_string_property(str(value))
    if field == "awakening":
        return make_bool_property(value)
    if field == "friendship_points":
        return make_int_property(int(value))
    return make_byte_property(int(value))


def _validate_property_wrapper(field: str, prop: Any) -> None:
    if not isinstance(prop, MutableMapping) or "type" not in prop:
        raise PalValidationError(
            f"{field}は解析済みGVASプロパティwrapperではありません"
        )
    prop_type = prop.get("type")
    if field in {"hp", "max_hp"}:
        if prop_type == "StructProperty" and prop.get("struct_type") == "FixedPoint64":
            return
        if prop_type in {
            "ByteProperty",
            "IntProperty",
            "Int64Property",
            "UInt64Property",
            "FloatProperty",
            "DoubleProperty",
        }:
            return
        raise PalValidationError(f"未対応のHP wrapper型です: {prop_type}")
    allowed = _ALLOWED_PROPERTY_TYPES.get(field)
    if allowed is not None and prop_type not in allowed:
        raise PalValidationError(f"未対応の{field} wrapper型です: {prop_type}")


def _coerce_for_property_type(prop_type: Any, value: Any, field: str) -> Any:
    bounds = {
        "ByteProperty": (0, 255),
        "IntProperty": (-2_147_483_648, 2_147_483_647),
        "Int64Property": (-9_223_372_036_854_775_808, SIGNED_INT64_MAX),
        "UInt64Property": (0, 18_446_744_073_709_551_615),
    }
    if prop_type not in bounds or isinstance(value, str):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise PalValidationError(
                f"{field}は{prop_type}へ小数値を保存できません"
            )
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise PalValidationError(f"{field}は{prop_type}用の整数で指定してください")
    minimum, maximum = bounds[prop_type]
    if not minimum <= value <= maximum:
        raise PalValidationError(
            f"{field}が{prop_type}の範囲（{minimum}～{maximum}）を超えています"
        )
    return value


def _set_scalar(raw: MutableMapping[str, Any], field: str, value: Any) -> None:
    key = _first_existing(raw, _RAW_KEYS[field])
    if key is None:
        if field not in _CREATABLE_SCALARS:
            raise PalValidationError(
                f"{_RAW_KEYS[field][0]}が存在しないため、この項目は新規作成しません"
            )
        key = _RAW_KEYS[field][0]
        # Palworld uses the British spelling in current saves.
        if field == "soul_defense":
            key = "Rank_Defence"
        raw[key] = _make_scalar(field, value)
        return

    prop = raw[key]
    _validate_property_wrapper(field, prop)
    if field in {"hp", "max_hp"} and prop.get("type") == "StructProperty":
        value = units_to_fixed_point(value)
    else:
        value = _coerce_for_property_type(prop.get("type"), value, field)
    try:
        set_property_scalar(prop, value)
    except (KeyError, TypeError, ValueError) as exc:
        raise PalValidationError(f"{key}を更新できません: {exc}") from exc


def _set_skills(raw: MutableMapping[str, Any], field: str, value: list[str]) -> None:
    key, array_type = _ARRAY_KEYS[field]
    try:
        set_array_values(raw, key, value, array_type=array_type, create=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise PalValidationError(f"{key}を更新できません: {exc}") from exc


def _set_effective_work_suitability(
    raw: MutableMapping[str, Any],
    desired: Mapping[str, int],
    catalog: GameDataCatalog,
    before_effective: Mapping[str, int],
) -> None:
    # A full JSON export contains every effective rank.  Treat entries equal to
    # the pre-patch snapshot as metadata/no-op so changing CharacterID or a
    # passive naturally changes its inherent rank instead of inventing upgrades.
    explicit = {
        str(work_type): int(rank)
        for work_type, rank in desired.items()
        if int(rank) != int(before_effective.get(str(work_type), 0))
    }
    if not explicit:
        return

    issues = _work_suitability_edit_issues(raw)
    if issues:
        raise PalValidationError(
            "work_suitabilityの正確なPalworld 1.0値を安全に算出できないため"
            "読取専用です: " + ", ".join(issues)
        )

    _added, base, passive, _effective = _work_suitability_context(raw, catalog)
    raw_updates: dict[str, int] = {}
    for work_type, requested in explicit.items():
        inherent = base.get(work_type, 0) + passive.get(work_type, 0)
        capped_inherent = min(10, inherent)
        if requested < capped_inherent:
            raise PalValidationError(
                f"work_suitability.{work_type}は固有ランク{capped_inherent}未満に"
                f"できません（基礎{base.get(work_type, 0)} + パッシブ"
                f"{passive.get(work_type, 0)}）"
            )
        raw_updates[work_type] = max(0, requested - inherent)
    try:
        set_work_suitability(raw, raw_updates)
    except (KeyError, TypeError, ValueError) as exc:
        raise PalValidationError(f"work_suitabilityを更新できません: {exc}") from exc

    after = _work_suitability_context(raw, catalog)[3]
    for work_type, requested in explicit.items():
        if after.get(work_type, 0) != requested:
            raise PalValidationError(
                f"work_suitability.{work_type}を安全に表現できません"
            )


def _apply_values(
    raw: MutableMapping[str, Any],
    values: Mapping[str, Any],
    catalog: GameDataCatalog,
) -> None:
    desired_work = values.get("work_suitability")
    before_effective = (
        _work_suitability_context(raw, catalog)[3]
        if isinstance(desired_work, Mapping)
        else {}
    )
    for field, value in values.items():
        if field == "work_suitability":
            continue
        if field in _ARRAY_KEYS:
            _set_skills(raw, field, list(value))
        else:
            _set_scalar(raw, field, value)
    if isinstance(desired_work, Mapping):
        _set_effective_work_suitability(
            raw, dict(desired_work), catalog, before_effective
        )


def _identity_key(value: Any) -> str | None:
    normalized = try_normalize_uid(property_scalar(value, value))
    if normalized:
        return normalized
    if value is None:
        return None
    text = str(value).strip()
    return text.casefold() if text else None


def _verify_identity_metadata(
    record: Any, patch: Mapping[str, Any], target_uid: str, raw: Mapping[str, Any]
) -> None:
    actual_instance = _identity_key(_instance_id(record))
    for name in ("pal_instance_id", "PalInstanceId", "instance_id", "InstanceId"):
        if name in patch and patch[name] is not None:
            supplied = _identity_key(patch[name])
            if supplied != actual_instance:
                raise PalValidationError(
                    f"{name}が選択したパルと一致しません（{patch[name]!r}）"
                )

    actual_owner = _owner_uid(record, raw)
    for name in ("owner_uid", "OwnerPlayerUId"):
        if name in patch and patch[name] is not None:
            supplied = try_normalize_uid(patch[name])
            if supplied != target_uid or supplied != actual_owner:
                raise PalOwnerMismatchError(
                    f"{name}が対象所有者{target_uid}と一致しません"
                )

    actual_container, actual_slot = _container_and_slot(record, raw)
    for name in ("container_id", "ContainerId"):
        if name in patch and patch[name] is not None:
            if _identity_key(patch[name]) != _identity_key(actual_container):
                raise PalValidationError(
                    f"{name}が現在のパルスロットと一致しません"
                )
    for name in ("slot_index", "SlotIndex"):
        if name in patch and patch[name] is not None and patch[name] != actual_slot:
            raise PalValidationError(f"{name}が現在のパルスロットと一致しません")


def _authorize(record: Any, raw: Mapping[str, Any], target_uid: Any) -> str:
    target = normalize_uid(target_uid)
    if _is_readonly(record):
        raise PalReadOnlyError("このパルレコードは読取専用です")
    if _is_inferred(record):
        raise PalReadOnlyError("所有者を推定した拠点配置パルは読取専用です")
    raw_owner = _identifier(raw.get("OwnerPlayerUId"))
    indexed_owner = _identifier(
        _member(record, "owner_uid", "owner_player_uid", default=None)
    )
    if indexed_owner is not None and indexed_owner != target:
        raise PalOwnerMismatchError(
            f"索引上のパル所有者{indexed_owner}が対象UID {target}と一致しません"
        )
    if raw_owner != target:
        raise PalOwnerMismatchError(
            f"パル所有者{raw_owner or '未設定'}が対象UID {target}と一致しません"
        )
    return target


def validate_patch(
    record_or_entry: Any,
    patch: Mapping[str, Any],
    target_uid: Any,
    config: ToolConfig | None = None,
    catalog: GameDataCatalog | None = None,
) -> dict[str, Any]:
    """Authorize and normalize a patch without mutating the live save tree."""

    if not isinstance(patch, Mapping):
        raise PalValidationError("パルの変更内容はJSONオブジェクト形式で指定してください")
    raw = _save_parameter(record_or_entry)
    target = _authorize(record_or_entry, raw, target_uid)
    _verify_identity_metadata(record_or_entry, patch, target, raw)
    selected_config = config or ToolConfig()
    selected_catalog = catalog or load_game_data_catalog()
    values = _validate_patch_values(
        _extract_patch(patch), selected_config, selected_catalog, raw
    )

    # Structural preflight: malformed/unknown wrappers are discovered without
    # partially modifying an otherwise valid Pal.
    trial = deepcopy(raw)
    _apply_values(trial, values, selected_catalog)
    return values


def apply_patch_to_pal(
    record_or_entry: Any,
    patch: Mapping[str, Any],
    target_uid: Any,
    config: ToolConfig | None = None,
    catalog: GameDataCatalog | None = None,
) -> PalPatchResult:
    """Atomically apply validated JSON fields and return their semantic diff."""

    raw = _save_parameter(record_or_entry)
    selected_catalog = catalog or load_game_data_catalog()
    values = validate_patch(
        record_or_entry,
        patch,
        target_uid=target_uid,
        config=config,
        catalog=selected_catalog,
    )
    trial = deepcopy(raw)
    _apply_values(trial, values, selected_catalog)

    changes: list[FieldChange] = []
    for field in values:
        before = _read_field(raw, field, selected_catalog)
        after = _read_field(trial, field, selected_catalog)
        if before != after:
            changes.append(
                FieldChange(
                    field=field,
                    before=None if before is MISSING else json_safe(before),
                    after=None if after is MISSING else json_safe(after),
                )
            )

    if changes:
        # validate_patch and the trial application have already proved that all
        # operations can succeed; applying now retains every existing wrapper
        # object instead of replacing the raw SaveParameter wholesale.
        changed_fields = {change.field for change in changes}
        _apply_values(
            raw,
            {field: value for field, value in values.items() if field in changed_fields},
            selected_catalog,
        )
    return PalPatchResult(_instance_id(record_or_entry), tuple(changes))


def _payload_items(payload: Any) -> list[Mapping[str, Any]]:
    if isinstance(payload, Mapping):
        for name in ("pals", "records", "items"):
            if name in payload:
                nested = payload[name]
                if not isinstance(nested, list):
                    raise PalValidationError(f"{name}はJSON配列で指定してください")
                if not all(isinstance(item, Mapping) for item in nested):
                    raise PalValidationError(
                        f"{name}の各項目はJSONオブジェクト形式で指定してください"
                    )
                return list(nested)
        if any(
            name in payload
            for name in ("pal_instance_id", "PalInstanceId", "instance_id", "InstanceId")
        ):
            return [payload]

        # Also accept an ID-keyed object for hand-authored advanced imports.
        items: list[Mapping[str, Any]] = []
        for instance_id, value in payload.items():
            if not isinstance(value, Mapping):
                raise PalValidationError(
                    "IDをキーにしたインポート値はJSONオブジェクト形式で指定してください"
                )
            copied = dict(value)
            copied.setdefault("pal_instance_id", str(instance_id))
            items.append(copied)
        return items
    if isinstance(payload, list):
        if not all(isinstance(item, Mapping) for item in payload):
            raise PalValidationError(
                "インポートする各項目はJSONオブジェクト形式で指定してください"
            )
        return list(payload)
    raise PalValidationError(
        "インポートJSONはパルのオブジェクトまたはパルの配列で指定してください"
    )


def _patch_instance_id(patch: Mapping[str, Any]) -> Any:
    for name in ("pal_instance_id", "PalInstanceId", "instance_id", "InstanceId"):
        if name in patch and patch[name] is not None:
            return patch[name]
    return None


def apply_import_payload(
    records: Iterable[Any],
    payload: Any,
    target_uid: Any,
    config: ToolConfig | None = None,
    catalog: GameDataCatalog | None = None,
) -> ImportResult:
    """Match JSON by Pal instance ID and safely apply only target-owned records.

    Missing/ambiguous IDs, read-only records, owner mismatches, and invalid
    fields are skipped with warnings.  Each accepted Pal remains atomic.
    """

    target = normalize_uid(target_uid)
    if isinstance(payload, Mapping):
        declared_uid = payload.get("target_player_uid")
        if declared_uid is not None and normalize_uid(declared_uid) != target:
            raise PalOwnerMismatchError(
                "インポートJSONのtarget_player_uidが選択中の対象UIDと一致しません"
            )
        schema_version = payload.get("schema_version")
        if schema_version is not None and schema_version != 1:
            raise PalValidationError(
                f"未対応のインポートschema_versionです: {schema_version!r}"
            )
    items = _payload_items(payload)
    selected_config = config or ToolConfig()
    selected_catalog = catalog or load_game_data_catalog()

    index: dict[str, Any] = {}
    ambiguous: set[str] = set()
    for record in records:
        key = _identity_key(_instance_id(record))
        if key is None:
            continue
        if key in index:
            ambiguous.add(key)
        else:
            index[key] = record
    for key in ambiguous:
        index.pop(key, None)

    results: list[PalPatchResult] = []
    warnings: list[str] = []
    payload_key_counts: dict[str, int] = {}
    for patch in items:
        key = _identity_key(_patch_instance_id(patch))
        if key is not None:
            payload_key_counts[key] = payload_key_counts.get(key, 0) + 1
    duplicated_payload_keys = {
        key for key, count in payload_key_counts.items() if count > 1
    }
    warned_duplicate_keys: set[str] = set()
    matched_count = 0
    changed_count = 0

    for position, patch in enumerate(items):
        supplied_id = _patch_instance_id(patch)
        key = _identity_key(supplied_id)
        label = str(supplied_id) if supplied_id is not None else f"項目{position + 1}"
        if key is None:
            warnings.append(
                f"{label}をスキップしました: PalInstanceId/instance_idがありません"
            )
            continue
        if key in duplicated_payload_keys:
            if key not in warned_duplicate_keys:
                warnings.append(
                    f"{label}をスキップしました: JSON内でinstance IDが重複しているため、"
                    "該当する全項目を無視しました"
                )
                warned_duplicate_keys.add(key)
            continue
        if key in ambiguous:
            warnings.append(
                f"{label}をスキップしました: セーブ内でinstance IDが重複しています"
            )
            continue
        record = index.get(key)
        if record is None:
            warnings.append(
                f"{label}をスキップしました: セーブ内にinstance IDが見つかりません"
            )
            continue
        matched_count += 1
        try:
            result = apply_patch_to_pal(
                record,
                patch,
                target_uid=target,
                config=selected_config,
                catalog=selected_catalog,
            )
        except PalEditError as exc:
            warnings.append(f"{label}をスキップしました: {exc}")
            continue
        results.append(result)
        changed_count += int(result.changed)

    applied_count = len(results)
    skipped_count = len(items) - applied_count
    return ImportResult(
        processed_count=len(items),
        matched_count=matched_count,
        applied_count=applied_count,
        changed_count=changed_count,
        skipped_count=skipped_count,
        results=tuple(results),
        warnings=tuple(warnings),
    )


# Friendly aliases for engine/GUI call sites.
pal_to_snapshot = snapshot_pal
snapshot_pal_record = snapshot_pal
apply_pal_patch = apply_patch_to_pal
import_pal_snapshots = apply_import_payload


__all__ = [
    "FieldChange",
    "ImportResult",
    "PalEditError",
    "PalOwnerMismatchError",
    "PalPatchResult",
    "PalReadOnlyError",
    "PalValidationError",
    "apply_import_payload",
    "apply_pal_patch",
    "apply_patch_to_pal",
    "import_pal_snapshots",
    "pal_to_snapshot",
    "snapshot_pal",
    "snapshot_pal_record",
    "snapshot_pals",
    "validate_patch",
]
