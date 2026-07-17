from __future__ import annotations

import base64
import math
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any


MISSING = object()

# Palworld 1.0 serializes ``GotWorkSuitabilityAddRankList`` in this order.
# Keeping a single canonical order makes newly created entries deterministic
# and gives every CLI/GUI consumer the same complete thirteen-key contract.
WORK_SUITABILITY_ORDER = (
    "EmitFlame",
    "Watering",
    "Seeding",
    "GenerateElectricity",
    "Handcraft",
    "Collection",
    "Deforest",
    "Mining",
    "OilExtraction",
    "ProductMedicine",
    "Cool",
    "Transport",
    "MonsterFarm",
)
WORK_SUITABILITY_IDS = frozenset(WORK_SUITABILITY_ORDER)
WORK_SUITABILITY_PROPERTY = "GotWorkSuitabilityAddRankList"
WORK_SUITABILITY_ENUM = "EPalWorkSuitability"
WORK_SUITABILITY_STRUCT = "PalWorkSuitabilityInfo"
ZERO_GUID = "00000000-0000-0000-0000-000000000000"


def property_scalar(prop: Any, default: Any = None) -> Any:
    """Return the semantic scalar while retaining the original wrapper elsewhere."""

    if not isinstance(prop, dict):
        return default if prop is None else prop
    prop_type = prop.get("type")
    value = prop.get("value", default)
    if prop_type in {"ByteProperty", "EnumProperty"} and isinstance(value, dict):
        return value.get("value", default)
    if prop_type == "StructProperty" and prop.get("struct_type") == "FixedPoint64":
        if isinstance(value, dict):
            return property_scalar(value.get("Value"), default)
    return value


def set_property_scalar(prop: dict[str, Any], value: Any) -> None:
    if not isinstance(prop, dict) or "type" not in prop:
        raise TypeError("デコード済みGVASプロパティのラッパーが必要です")
    prop_type = prop.get("type")
    if prop_type in {"ByteProperty", "EnumProperty"}:
        wrapped = prop.get("value")
        if not isinstance(wrapped, dict) or "value" not in wrapped:
            raise TypeError(f"{prop_type}の構造が不正です")
        wrapped["value"] = value
        return
    if prop_type == "StructProperty" and prop.get("struct_type") == "FixedPoint64":
        wrapped = prop.get("value")
        if not isinstance(wrapped, dict) or "Value" not in wrapped:
            raise TypeError("FixedPoint64 StructPropertyの構造が不正です")
        set_property_scalar(wrapped["Value"], value)
        return
    if "value" not in prop:
        raise TypeError(f"{prop_type or 'プロパティ'}の構造が不正です")
    prop["value"] = value


def make_byte_property(value: int) -> dict[str, Any]:
    return {
        "id": None,
        "value": {"type": "None", "value": int(value)},
        "type": "ByteProperty",
    }


def make_int_property(value: int) -> dict[str, Any]:
    return {"id": None, "value": int(value), "type": "IntProperty"}


def make_int64_property(value: int) -> dict[str, Any]:
    return {"id": None, "value": int(value), "type": "Int64Property"}


def make_bool_property(value: bool) -> dict[str, Any]:
    if not isinstance(value, bool):
        raise TypeError("BoolPropertyの値は真偽値で指定してください")
    return {"id": None, "value": value, "type": "BoolProperty"}


def make_string_property(value: str, *, name: bool = False) -> dict[str, Any]:
    return {
        "id": None,
        "value": str(value),
        "type": "NameProperty" if name else "StrProperty",
    }


def make_enum_property(enum_type: str, value: str) -> dict[str, Any]:
    return {
        "id": None,
        "value": {"type": enum_type, "value": value},
        "type": "EnumProperty",
    }


def array_values(prop: Any) -> list[Any]:
    if not isinstance(prop, dict):
        return []
    value = prop.get("value")
    if isinstance(value, dict):
        values = value.get("values", [])
    else:
        values = value
    return list(values) if isinstance(values, (list, tuple)) else []


def set_array_values(
    raw: dict[str, Any],
    key: str,
    values: list[Any],
    *,
    array_type: str,
    create: bool = True,
) -> None:
    prop = raw.get(key)
    if prop is None:
        if not create:
            raise KeyError(f"{key}が存在しないため、配列を更新できません")
        raw[key] = {
            "array_type": array_type,
            "id": None,
            "value": {"values": list(values)},
            "type": "ArrayProperty",
        }
        return
    if not isinstance(prop, dict) or prop.get("type") != "ArrayProperty":
        raise TypeError(f"{key}はArrayPropertyではありません")
    if prop.get("array_type") != array_type:
        raise TypeError(
            f"{key}の配列型は{prop.get('array_type')}です。{array_type}が必要です"
        )
    value = prop.get("value")
    if not isinstance(value, dict) or "values" not in value:
        raise TypeError(f"{key}のArrayProperty構造が不正です")
    value["values"] = list(values)


def fixed_point_to_units(prop: Any, default: Any = None) -> Any:
    raw = property_scalar(prop, default)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default
    if raw % 1000 == 0:
        return int(raw // 1000)
    return raw / 1000


def units_to_fixed_point(value: int | float) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("HPは数値で指定してください")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("HPは有限の数値で指定してください")
    scaled = value * 1000
    if isinstance(scaled, float) and not scaled.is_integer():
        raise ValueError("HPは小数第3位まで指定できます")
    return int(scaled)


def get_work_suitability(raw: dict[str, Any]) -> dict[str, int]:
    result: dict[str, int] = {}
    for item in array_values(raw.get("GotWorkSuitabilityAddRankList")):
        if not isinstance(item, dict):
            continue
        work_type = property_scalar(item.get("WorkSuitability"), "")
        rank = property_scalar(item.get("Rank"), 0)
        if not isinstance(work_type, str):
            continue
        short_name = work_type.split("::")[-1]
        # Do not coerce malformed/future scalar shapes.  In particular,
        # ``int(float("inf"))`` raises OverflowError and used to make a
        # read-only snapshot fail before the original wrapper could be
        # preserved.  Only the exact game range is exposed as a semantic rank;
        # structure validation separately marks every other value read-only.
        if (
            isinstance(rank, bool)
            or not isinstance(rank, int)
            or not 0 <= rank <= 10
        ):
            continue
        result[short_name] = rank
    return result


def make_work_suitability_item(work_type: str, rank: int) -> dict[str, Any]:
    """Create one canonical Palworld 1.0 work-suitability struct entry."""

    if work_type not in WORK_SUITABILITY_IDS:
        raise KeyError(f"不明な作業適性項目です: {work_type}")
    if isinstance(rank, bool) or not isinstance(rank, int):
        raise ValueError(f"作業適性{work_type}のランクは整数で指定してください")
    if not 0 <= rank <= 10:
        raise ValueError(f"作業適性{work_type}のランクは0～10で指定してください")
    return {
        "WorkSuitability": make_enum_property(
            WORK_SUITABILITY_ENUM,
            f"{WORK_SUITABILITY_ENUM}::{work_type}",
        ),
        "Rank": make_int_property(rank),
    }


def make_work_suitability_property(
    ranks: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Create the exact StructProperty array wrapper used by Palworld 1.0."""

    values: list[dict[str, Any]] = []
    supplied = dict(ranks or {})
    for work_type in WORK_SUITABILITY_ORDER:
        if work_type in supplied:
            values.append(make_work_suitability_item(work_type, supplied.pop(work_type)))
    if supplied:
        raise KeyError(
            "不明な作業適性項目です: " + ", ".join(sorted(map(str, supplied)))
        )
    return {
        "array_type": "StructProperty",
        "id": None,
        "value": {
            "prop_name": WORK_SUITABILITY_PROPERTY,
            "prop_type": "StructProperty",
            "values": values,
            "type_name": WORK_SUITABILITY_STRUCT,
            "id": ZERO_GUID,
        },
        "type": "ArrayProperty",
    }


def _zero_guid(value: Any) -> bool:
    return str(value).lower() == ZERO_GUID


def work_suitability_structure_issues(raw: Mapping[str, Any]) -> tuple[str, ...]:
    """Describe layouts that must remain read-only instead of being guessed.

    An absent property is a known Palworld layout and can be created safely.
    Once present, the wrapper and every entry must match the documented 1.0
    StructProperty schema. Unknown data is left untouched and reported so the
    caller can fail closed.
    """

    if WORK_SUITABILITY_PROPERTY not in raw:
        return ()
    prop = raw[WORK_SUITABILITY_PROPERTY]
    issues: list[str] = []
    if not isinstance(prop, Mapping):
        return ("malformed_work_suitability_property",)
    if prop.get("type") != "ArrayProperty":
        issues.append("work_suitability_not_array_property")
    if prop.get("array_type") != "StructProperty":
        issues.append("work_suitability_not_struct_array")
    if prop.get("id") is not None:
        issues.append("unexpected_work_suitability_property_id")
    unknown_prop_fields = set(prop) - {"array_type", "id", "value", "type"}
    if unknown_prop_fields:
        issues.append("unknown_work_suitability_property_fields")

    value = prop.get("value")
    if not isinstance(value, Mapping):
        issues.append("malformed_work_suitability_array_value")
        return tuple(dict.fromkeys(issues))
    expected_metadata = {
        "prop_name": WORK_SUITABILITY_PROPERTY,
        "prop_type": "StructProperty",
        "type_name": WORK_SUITABILITY_STRUCT,
    }
    for key, expected in expected_metadata.items():
        if value.get(key) != expected:
            issues.append(f"unexpected_work_suitability_{key}")
    if not _zero_guid(value.get("id")):
        issues.append("unexpected_work_suitability_struct_id")
    unknown_value_fields = set(value) - {
        "prop_name",
        "prop_type",
        "values",
        "type_name",
        "id",
    }
    if unknown_value_fields:
        issues.append("unknown_work_suitability_array_fields")
    values = value.get("values")
    if not isinstance(values, list):
        issues.append("malformed_work_suitability_values")
        return tuple(dict.fromkeys(issues))

    seen: set[str] = set()
    for item in values:
        if not isinstance(item, Mapping):
            issues.append("malformed_added_rank_entry")
            continue
        if set(item) - {"WorkSuitability", "Rank"}:
            issues.append("unknown_added_rank_entry_fields")

        work_prop = item.get("WorkSuitability")
        if not isinstance(work_prop, Mapping):
            issues.append("malformed_work_suitability_key")
            continue
        if (
            work_prop.get("type") != "EnumProperty"
            or work_prop.get("id") is not None
            or set(work_prop) - {"id", "value", "type"}
        ):
            issues.append("malformed_work_suitability_enum_wrapper")
        wrapped = work_prop.get("value")
        if not isinstance(wrapped, Mapping):
            issues.append("malformed_work_suitability_key")
            continue
        if (
            wrapped.get("type") != WORK_SUITABILITY_ENUM
            or set(wrapped) - {"type", "value"}
        ):
            issues.append("malformed_work_suitability_enum_value")
        full_name = wrapped.get("value")
        if not isinstance(full_name, str) or not full_name.startswith(
            f"{WORK_SUITABILITY_ENUM}::"
        ):
            issues.append("malformed_work_suitability_key")
            continue
        short_name = full_name.rsplit("::", 1)[-1]
        if short_name not in WORK_SUITABILITY_IDS:
            issues.append(f"unknown_work_suitability_key:{short_name}")
        elif short_name in seen:
            issues.append(f"duplicate_work_suitability_key:{short_name}")
        seen.add(short_name)

        rank_prop = item.get("Rank")
        if not isinstance(rank_prop, Mapping):
            issues.append(f"malformed_work_suitability_rank:{short_name}")
            continue
        if (
            rank_prop.get("type") != "IntProperty"
            or rank_prop.get("id") is not None
            or set(rank_prop) - {"id", "value", "type"}
        ):
            issues.append(f"malformed_work_suitability_rank:{short_name}")
            continue
        rank = rank_prop.get("value")
        if isinstance(rank, bool) or not isinstance(rank, int) or not 0 <= rank <= 10:
            issues.append(f"invalid_work_suitability_rank:{short_name}")
    return tuple(dict.fromkeys(issues))


def _normalized_work_updates(updates: Mapping[str, int]) -> dict[str, int]:
    normalized: dict[str, int] = {}
    for raw_name, rank in updates.items():
        if not isinstance(raw_name, str) or not raw_name:
            raise KeyError(f"不明な作業適性項目です: {raw_name!r}")
        if "::" in raw_name and not raw_name.startswith(
            f"{WORK_SUITABILITY_ENUM}::"
        ):
            raise KeyError(f"不明な作業適性項目です: {raw_name}")
        work_type = raw_name.rsplit("::", 1)[-1]
        if work_type not in WORK_SUITABILITY_IDS:
            raise KeyError(f"不明な作業適性項目です: {raw_name}")
        if work_type in normalized:
            raise KeyError(f"作業適性項目が重複しています: {work_type}")
        if isinstance(rank, bool) or not isinstance(rank, int):
            raise ValueError(f"作業適性{work_type}のランクは整数で指定してください")
        if not 0 <= rank <= 10:
            raise ValueError(f"作業適性{work_type}のランクは0～10で指定してください")
        normalized[work_type] = rank
    return normalized


def set_work_suitability(
    raw: dict[str, Any], updates: Mapping[str, int]
) -> list[str]:
    """Atomically update/create known ranks while preserving unknown data.

    Missing properties and missing known entries are canonical Palworld 1.0
    layouts and are created as needed. A present unknown or malformed layout is
    never rewritten: validation completes before the first mutation.
    """

    normalized = _normalized_work_updates(updates)
    if not normalized:
        return []
    issues = work_suitability_structure_issues(raw)
    if issues:
        raise TypeError(
            "GotWorkSuitabilityAddRankListの構造が不明なため更新できません: "
            + ", ".join(issues)
        )

    if WORK_SUITABILITY_PROPERTY not in raw:
        raw[WORK_SUITABILITY_PROPERTY] = make_work_suitability_property(normalized)
        return [key for key in WORK_SUITABILITY_ORDER if key in normalized]
    prop = raw[WORK_SUITABILITY_PROPERTY]

    assert isinstance(prop, dict)
    value = prop["value"]
    assert isinstance(value, dict)
    values = value["values"]
    assert isinstance(values, list)
    by_name: dict[str, dict[str, Any]] = {}
    for item in values:
        full_name = property_scalar(item["WorkSuitability"], "")
        by_name[str(full_name).rsplit("::", 1)[-1]] = item

    changed: list[str] = []
    for work_type in WORK_SUITABILITY_ORDER:
        if work_type not in normalized:
            continue
        rank = normalized[work_type]
        item = by_name.get(work_type)
        if item is None:
            values.append(make_work_suitability_item(work_type, rank))
            changed.append(work_type)
            continue
        rank_prop = item["Rank"]
        if property_scalar(rank_prop, None) != rank:
            set_property_scalar(rank_prop, rank)
            changed.append(work_type)
    return changed


def unreal_ticks_to_iso(value: Any) -> str | None:
    """Convert .NET/Unreal 100 ns ticks from year 1 when representable."""

    try:
        ticks = int(value)
        if ticks < 0:
            return None
        epoch = datetime(1, 1, 1, tzinfo=timezone.utc)
        converted = epoch + timedelta(microseconds=ticks // 10)
        return converted.isoformat().replace("+00:00", "Z")
    except (OverflowError, TypeError, ValueError):
        return None


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"__bytes_base64__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return str(value)


def character_parameter(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    value = entry.get("value", {}).get("RawData", {}).get("value", {})
    parameter = value.get("object", {}).get("SaveParameter", {}).get("value")
    return parameter if isinstance(parameter, dict) else None
