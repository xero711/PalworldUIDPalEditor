from __future__ import annotations

import uuid

import pytest

from tests.dynamic_importer import import_from


identifiers = import_from("uid_pal_editor.identifiers")

TARGET = "01234567000000000000000000000000"
HYPHENATED = "01234567-0000-0000-0000-000000000000"


@pytest.mark.parametrize(
    "value",
    [
        TARGET,
        f"UID{TARGET}",
        HYPHENATED,
        f"uid{{{HYPHENATED}}}",
        uuid.UUID(HYPHENATED),
        bytes.fromhex(TARGET),
        bytearray.fromhex(TARGET),
        list(bytes.fromhex(TARGET)),
        {"type": "StructProperty", "value": uuid.UUID(HYPHENATED)},
    ],
)
def test_normalize_uid_accepts_supported_exact_forms(value):
    assert identifiers.normalize_uid(value) == TARGET


def test_normalize_uid_supports_unreal_little_endian_bytes_explicitly():
    raw = uuid.UUID(HYPHENATED).bytes_le
    assert identifiers.normalize_uid(raw, byte_order="little") == TARGET


@pytest.mark.parametrize(
    "value",
    [
        f"{TARGET}0",
        TARGET[:-1],
        f"prefix-{TARGET}",
        "01234567_0000_0000_0000_000000000000",
        b"too short",
        None,
    ],
)
def test_normalize_uid_rejects_non_exact_user_input(value):
    with pytest.raises(identifiers.UIDValidationError):
        identifiers.normalize_uid(value)


def test_uid_validation_error_is_japanese() -> None:
    with pytest.raises(identifiers.UIDValidationError) as caught:
        identifiers.normalize_uid("UID-INVALID")

    assert "16進数32桁" in str(caught.value)
    assert "must contain" not in str(caught.value)


def test_recursive_find_uid_paths_handles_uuid_and_both_byte_orders():
    canonical = uuid.UUID(HYPHENATED)
    value = {
        "direct": canonical,
        "nested": [{"value": HYPHENATED}],
        "canonical_bytes": canonical.bytes,
        "unreal_bytes": canonical.bytes_le,
        "not_a_substring_match": f"x{TARGET}x",
    }
    value["cycle"] = value

    assert identifiers.recursive_find_uid_paths(value, f"UID{TARGET}") == [
        "$.direct",
        "$.nested[0].value",
        "$.canonical_bytes",
        "$.unreal_bytes",
    ]


def test_recursive_find_uid_paths_honors_result_limit():
    value = [TARGET, TARGET, TARGET]
    assert identifiers.recursive_find_uid_paths(value, TARGET, max_results=2) == [
        "$[0]",
        "$[1]",
    ]
