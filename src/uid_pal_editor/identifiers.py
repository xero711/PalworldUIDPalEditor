"""Identifier normalization and recursive UID discovery helpers.

Palworld serializes GUID-like identifiers in several forms: compact strings,
hyphenated strings, :class:`uuid.UUID` objects, palsav ``UUID`` objects, and
occasionally raw 16-byte buffers.  This module gives the CLI and GUI one strict
normal form without depending on palsav itself.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal


UID_HEX_LENGTH = 32
ZERO_UID = "0" * UID_HEX_LENGTH

_COMPACT_UID_RE = re.compile(r"^[0-9A-Fa-f]{32}$")
_HYPHENATED_UID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
_IDENTIFIER_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class UIDValidationError(ValueError):
    """Raised when a value is not an exact Palworld 128-bit UID."""


def _unwrap_property_value(value: Any) -> Any:
    """Unwrap a GVAS property envelope without walking arbitrary mappings."""

    seen: set[int] = set()
    while isinstance(value, Mapping) and "value" in value:
        marker = id(value)
        if marker in seen:
            break
        seen.add(marker)

        # A plain domain mapping can legitimately contain a field named
        # ``value``.  Only unwrap shapes which look like GVAS properties.
        if len(value) != 1 and not any(
            key in value for key in ("type", "id", "struct_type", "array_type")
        ):
            break
        value = value["value"]
    return value


def _coerce_byte_sequence(value: Any) -> bytes | None:
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, Sequence) and not isinstance(value, str):
        try:
            return bytes(value)
        except (TypeError, ValueError):
            return None
    return None


def _normalize_text_uid(value: str) -> str:
    text = value.strip()
    if text[:3].casefold() == "uid":
        text = text[3:]

    if text.startswith("{") or text.endswith("}"):
        if not (text.startswith("{") and text.endswith("}")):
            raise UIDValidationError(f"UIDの波括弧が正しくありません: {value!r}")
        text = text[1:-1]

    if _COMPACT_UID_RE.fullmatch(text):
        return text.upper()
    if _HYPHENATED_UID_RE.fullmatch(text):
        return text.replace("-", "").upper()
    raise UIDValidationError(
        "UIDは16進数32桁で指定してください。UID接頭辞または標準GUIDの"
        "ハイフン表記も使用できます"
    )


def normalize_uid(
    value: Any,
    *,
    byte_order: Literal["canonical", "little"] = "canonical",
) -> str:
    """Return an uppercase, hyphen-free 32-hex UID.

    String validation is deliberately strict: arbitrary punctuation is not
    stripped and an extra or missing hex digit is rejected.  Raw bytes default
    to canonical/network UUID order.  Pass ``byte_order="little"`` for Unreal
    GUID bytes (equivalent to :attr:`uuid.UUID.bytes_le`).
    """

    value = _unwrap_property_value(value)

    if isinstance(value, uuid.UUID):
        return value.hex.upper()

    raw = _coerce_byte_sequence(value)
    if raw is not None:
        if len(raw) != 16:
            raise UIDValidationError(
                f"UIDのバイト表現は16バイトである必要があります。入力: {len(raw)}バイト"
            )
        if byte_order == "canonical":
            return raw.hex().upper()
        if byte_order == "little":
            return uuid.UUID(bytes_le=raw).hex.upper()
        raise UIDValidationError(f"未対応のUIDバイト順です: {byte_order!r}")

    if isinstance(value, str):
        return _normalize_text_uid(value)

    # palsav.archive.UUID intentionally remains an optional dependency.  Its
    # string form is canonical, so duck-typing it keeps this helper lightweight.
    if value is not None:
        try:
            return _normalize_text_uid(str(value))
        except UIDValidationError:
            pass

    raise UIDValidationError(f"未対応のUID値です: {value!r}")


def try_normalize_uid(
    value: Any,
    *,
    byte_order: Literal["canonical", "little"] = "canonical",
) -> str | None:
    """Best-effort counterpart to :func:`normalize_uid`."""

    try:
        return normalize_uid(value, byte_order=byte_order)
    except (TypeError, ValueError):
        return None


def _uid_variants(value: Any) -> set[str]:
    """Return plausible canonical forms for a serialized UID scalar."""

    value = _unwrap_property_value(value)
    raw = _coerce_byte_sequence(value)
    if raw is not None and len(raw) == 16:
        return {
            raw.hex().upper(),
            uuid.UUID(bytes_le=raw).hex.upper(),
        }

    normalized = try_normalize_uid(value)
    if normalized is not None:
        return {normalized}

    raw_attr = getattr(value, "raw_bytes", None)
    if isinstance(raw_attr, bytes) and len(raw_attr) == 16:
        return {
            raw_attr.hex().upper(),
            uuid.UUID(bytes_le=raw_attr).hex.upper(),
        }
    return set()


def uid_matches(candidate: Any, target_uid: Any) -> bool:
    """Compare a serialized candidate with a strict target UID."""

    target = normalize_uid(target_uid)
    return target in _uid_variants(candidate)


def _append_mapping_path(path: str, key: Any) -> str:
    if isinstance(key, str) and _IDENTIFIER_KEY_RE.fullmatch(key):
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def recursive_find_uid_paths(
    value: Any,
    target_uid: Any,
    *,
    root_path: str = "$",
    include_mapping_keys: bool = True,
    max_results: int | None = None,
) -> list[str]:
    """Find exact UID occurrences in an arbitrary decoded save structure.

    The traversal is cycle-safe, understands Unreal little-endian raw GUID
    buffers, and never performs substring matching.  This prevents a 33-digit
    typo or an unrelated string containing the UID from being reported.
    """

    target = normalize_uid(target_uid)
    matches: list[str] = []
    seen: set[int] = set()

    def full() -> bool:
        return max_results is not None and len(matches) >= max_results

    def visit(node: Any, path: str) -> None:
        if full():
            return

        if isinstance(node, Mapping):
            marker = id(node)
            if marker in seen:
                return
            seen.add(marker)
            for key, child in node.items():
                child_path = _append_mapping_path(path, key)
                if include_mapping_keys and target in _uid_variants(key):
                    matches.append(f"{path}[key={key!r}]")
                    if full():
                        return
                visit(child, child_path)
            return

        if isinstance(node, (list, tuple)):
            marker = id(node)
            if marker in seen:
                return
            seen.add(marker)
            for index, child in enumerate(node):
                visit(child, f"{path}[{index}]")
                if full():
                    return
            return

        if target in _uid_variants(node):
            matches.append(path)

    visit(value, root_path)
    return matches


__all__ = [
    "UID_HEX_LENGTH",
    "UIDValidationError",
    "ZERO_UID",
    "normalize_uid",
    "recursive_find_uid_paths",
    "try_normalize_uid",
    "uid_matches",
]
