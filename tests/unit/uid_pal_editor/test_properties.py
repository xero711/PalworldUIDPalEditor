from __future__ import annotations

import json

import pytest

from tests.dynamic_importer import import_from


config = import_from("uid_pal_editor.config")
properties = import_from("uid_pal_editor.properties")


def _work_item(name: str, rank: int) -> dict:
    return {
        "WorkSuitability": properties.make_enum_property(
            "EPalWorkSuitability", f"EPalWorkSuitability::{name}"
        ),
        "Rank": properties.make_int_property(rank),
    }


def _work_property(ranks: dict[str, int]) -> dict:
    return properties.make_work_suitability_property(ranks)


@pytest.mark.parametrize(
    ("prop", "default", "expected"),
    [
        (7, None, 7),
        (None, "missing", "missing"),
        ({"type": "IntProperty", "value": -12}, None, -12),
        (
            {
                "type": "ByteProperty",
                "value": {"type": "None", "value": 42},
            },
            None,
            42,
        ),
        (
            {
                "type": "EnumProperty",
                "value": {"type": "EGender", "value": "EGender::Male"},
            },
            None,
            "EGender::Male",
        ),
        (
            {
                "type": "StructProperty",
                "struct_type": "FixedPoint64",
                "value": {
                    "Value": {
                        "type": "Int64Property",
                        "id": None,
                        "value": 12_345,
                    }
                },
            },
            None,
            12_345,
        ),
    ],
)
def test_property_scalar_unwraps_supported_property_shapes(prop, default, expected):
    assert properties.property_scalar(prop, default) == expected


def test_set_property_scalar_updates_value_without_replacing_wrappers():
    direct = properties.make_int64_property(-(2**63))
    byte = properties.make_byte_property(1)
    fixed = {
        "type": "StructProperty",
        "struct_type": "FixedPoint64",
        "struct_id": "unchanged",
        "id": None,
        "value": {"Value": properties.make_int64_property(1_000)},
    }

    properties.set_property_scalar(direct, 2**63 - 1)
    properties.set_property_scalar(byte, 100)
    properties.set_property_scalar(fixed, 99_500)

    assert direct == {
        "id": None,
        "value": 2**63 - 1,
        "type": "Int64Property",
    }
    assert byte["value"] == {"type": "None", "value": 100}
    assert fixed["struct_id"] == "unchanged"
    assert fixed["value"]["Value"]["value"] == 99_500


@pytest.mark.parametrize(
    "malformed",
    [
        None,
        {},
        {"type": "IntProperty"},
        {"type": "ByteProperty", "value": 1},
        {
            "type": "StructProperty",
            "struct_type": "FixedPoint64",
            "value": {},
        },
    ],
)
def test_set_property_scalar_rejects_malformed_wrappers(malformed):
    with pytest.raises(TypeError, match="構造が不正|ラッパーが必要"):
        properties.set_property_scalar(malformed, 1)


def test_property_factories_preserve_declared_gvas_types():
    assert properties.make_bool_property(True) == {
        "id": None,
        "value": True,
        "type": "BoolProperty",
    }
    assert properties.make_int_property(3)["type"] == "IntProperty"
    assert properties.make_int64_property(-3) == {
        "id": None,
        "value": -3,
        "type": "Int64Property",
    }
    assert properties.make_string_property("Pal")["type"] == "StrProperty"
    assert properties.make_string_property("SheepBall", name=True)["type"] == (
        "NameProperty"
    )
    enum = properties.make_enum_property("EPalGenderType", "Male")
    assert properties.property_scalar(enum) == "Male"


@pytest.mark.parametrize(
    ("prop", "expected"),
    [
        ({"value": {"values": [1, 2]}}, [1, 2]),
        ({"value": [1, 2]}, [1, 2]),
        ({"value": {"values": (1, 2)}}, [1, 2]),
        ({"value": {"values": "not-a-list"}}, []),
        (None, []),
    ],
)
def test_array_values_accepts_decoded_list_shapes_without_exposing_storage(
    prop, expected
):
    result = properties.array_values(prop)
    assert result == expected
    if result:
        result.append(99)
        assert properties.array_values(prop) == expected


def test_set_array_values_creates_and_updates_only_matching_array_types():
    raw: dict = {}
    properties.set_array_values(
        raw, "PassiveSkillList", ["Passive_A"], array_type="NameProperty"
    )
    created = raw["PassiveSkillList"]
    assert created == {
        "array_type": "NameProperty",
        "id": None,
        "value": {"values": ["Passive_A"]},
        "type": "ArrayProperty",
    }

    properties.set_array_values(
        raw,
        "PassiveSkillList",
        ["Passive_B", "Passive_C"],
        array_type="NameProperty",
    )
    assert properties.array_values(created) == ["Passive_B", "Passive_C"]

    with pytest.raises(TypeError, match="EnumPropertyが必要"):
        properties.set_array_values(
            raw, "PassiveSkillList", [], array_type="EnumProperty"
        )
    with pytest.raises(KeyError, match="存在しないため、配列を更新できません"):
        properties.set_array_values(
            raw, "EquipWaza", [], array_type="EnumProperty", create=False
        )


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [(0, 0), (1_000, 1), (12_345, 12.345), (-1_500, -1.5)],
)
def test_fixed_point_to_units_uses_palworld_thousandths(raw_value, expected):
    wrapped = {
        "type": "StructProperty",
        "struct_type": "FixedPoint64",
        "value": {"Value": properties.make_int64_property(raw_value)},
    }
    assert properties.fixed_point_to_units(wrapped) == expected


@pytest.mark.parametrize(
    ("units", "expected"),
    [(0, 0), (10, 10_000), (1.25, 1_250), (-0.001, -1)],
)
def test_units_to_fixed_point_encodes_exact_thousandths(units, expected):
    assert properties.units_to_fixed_point(units) == expected


@pytest.mark.parametrize("value", [True, "1", None, object()])
def test_units_to_fixed_point_rejects_non_numeric_values(value):
    with pytest.raises(TypeError, match="HPは数値で指定してください"):
        properties.units_to_fixed_point(value)


def test_units_to_fixed_point_rejects_more_than_three_decimal_places():
    with pytest.raises(ValueError, match="HPは小数第3位まで"):
        properties.units_to_fixed_point(1.2345)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_units_to_fixed_point_rejects_non_finite_values_in_japanese(value):
    with pytest.raises(ValueError, match="HPは有限の数値"):
        properties.units_to_fixed_point(value)


def test_work_suitability_read_and_update_preserves_existing_entries():
    raw = {
        "GotWorkSuitabilityAddRankList": _work_property(
            {"EmitFlame": 1, "Mining": 2}
        )
    }

    assert properties.get_work_suitability(raw) == {"EmitFlame": 1, "Mining": 2}
    changed = properties.set_work_suitability(
        raw,
        {
            "EmitFlame": 4,
            "EPalWorkSuitability::Mining": 5,
        },
    )

    assert changed == ["EmitFlame", "Mining"]
    assert properties.get_work_suitability(raw) == {"EmitFlame": 4, "Mining": 5}


def test_work_suitability_creates_absent_property_and_missing_known_entries():
    raw: dict = {}
    assert properties.set_work_suitability(raw, {"Mining": 5}) == ["Mining"]
    prop = raw["GotWorkSuitabilityAddRankList"]
    assert prop["array_type"] == "StructProperty"
    assert prop["value"]["prop_name"] == "GotWorkSuitabilityAddRankList"
    assert prop["value"]["prop_type"] == "StructProperty"
    assert prop["value"]["type_name"] == "PalWorkSuitabilityInfo"
    assert str(prop["value"]["id"]) == properties.ZERO_GUID

    assert properties.set_work_suitability(raw, {"Watering": 4}) == ["Watering"]
    assert properties.get_work_suitability(raw) == {"Mining": 5, "Watering": 4}


def test_work_suitability_unknown_or_malformed_layout_is_atomic():
    raw = {"GotWorkSuitabilityAddRankList": _work_property({"Mining": 1})}
    raw["GotWorkSuitabilityAddRankList"]["value"]["values"].append(
        _work_item("FutureWork", 2)
    )
    before = json.loads(json.dumps(raw))
    with pytest.raises(TypeError, match="構造が不明"):
        properties.set_work_suitability(raw, {"Watering": 5})
    assert raw == before


def test_present_null_work_suitability_is_readonly_and_never_overwritten():
    raw = {"GotWorkSuitabilityAddRankList": None}
    before = dict(raw)

    assert properties.work_suitability_structure_issues(raw) == (
        "malformed_work_suitability_property",
    )
    with pytest.raises(TypeError, match="構造が不明"):
        properties.set_work_suitability(raw, {"Mining": 5})
    assert raw == before


@pytest.mark.parametrize(
    "rank",
    [True, 1.5, float("nan"), float("inf"), float("-inf"), -1, 11],
)
def test_malformed_work_rank_is_readonly_without_coercion_or_exception(rank):
    raw = {"GotWorkSuitabilityAddRankList": _work_property({"Mining": 1})}
    raw["GotWorkSuitabilityAddRankList"]["value"]["values"][0]["Rank"][
        "value"
    ] = rank
    before_rank = raw["GotWorkSuitabilityAddRankList"]["value"]["values"][0][
        "Rank"
    ]["value"]

    assert "invalid_work_suitability_rank:Mining" in (
        properties.work_suitability_structure_issues(raw)
    )
    assert properties.get_work_suitability(raw) == {}
    with pytest.raises(TypeError, match="構造が不明"):
        properties.set_work_suitability(raw, {"Watering": 5})
    preserved_rank = raw["GotWorkSuitabilityAddRankList"]["value"]["values"][0][
        "Rank"
    ]["value"]
    if isinstance(rank, float) and rank != rank:
        assert isinstance(preserved_rank, float) and preserved_rank != preserved_rank
    else:
        assert preserved_rank == before_rank


def test_work_suitability_rejects_non_integer_rank_in_japanese():
    raw = {
        "GotWorkSuitabilityAddRankList": _work_property({"Mining": 1})
    }

    with pytest.raises(ValueError, match="作業適性Miningのランクは整数"):
        properties.set_work_suitability(raw, {"Mining": object()})
    assert properties.get_work_suitability(raw) == {"Mining": 1}


@pytest.mark.parametrize("rank", [-1, 11, True, 1.5, "5"])
def test_work_suitability_enforces_fixed_game_range(rank):
    raw: dict = {}
    with pytest.raises(ValueError, match="整数|0～10"):
        properties.set_work_suitability(raw, {"Mining": rank})
    assert raw == {}


def test_json_safe_encodes_bytes_and_nested_sequences():
    assert properties.json_safe({"raw": b"\x00\xff", "pair": (1, 2)}) == {
        "raw": {"__bytes_base64__": "AP8="},
        "pair": [1, 2],
    }


def test_config_roundtrip_ignores_future_keys_and_preserves_limits(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "max_level": 100,
                "max_iv": 120,
                "allow_unknown_passive_skills": True,
                "future_option": "ignored",
            }
        ),
        encoding="utf-8",
    )

    loaded = config.load_config(path)

    assert loaded.max_level == 100
    assert loaded.max_iv == 120
    assert loaded.allow_unknown_passive_skills is True
    assert "future_option" not in loaded.to_mapping()
    loaded.validate()


def test_missing_config_uses_valid_defaults(tmp_path):
    loaded = config.load_config(tmp_path / "missing.json")
    assert loaded == config.ToolConfig()
    loaded.validate()


def test_write_default_config_produces_reloadable_utf8_json(tmp_path):
    path = config.write_default_config(tmp_path / "nested" / "config.json")
    assert path.read_bytes().endswith(b"\n")
    assert config.load_config(path) == config.ToolConfig()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"max_level": 0}, "1以上の整数"),
        ({"max_iv": True}, "1以上の整数"),
        ({"max_exp": 2**63}, "符号付きInt64の上限"),
        ({"max_friendship_points": 250_001}, "新規編集時の安全上限"),
        ({"max_friendship_points": 2**31}, "新規編集時の安全上限"),
        ({"max_hp": 9_223_372_036_854_776}, "表現できる上限"),
        ({"allow_unknown_active_skills": "false"}, "JSONの真偽値"),
        ({"require_server_stopped_for_save": 1}, "JSONの真偽値"),
        ({"require_catalog_build_match_for_save": False}, "無効にできません"),
    ],
)
def test_config_rejects_limits_that_cannot_be_serialized_safely(overrides, message):
    with pytest.raises(ValueError, match=message):
        config.ToolConfig.from_mapping(overrides)


@pytest.mark.parametrize("payload", ["[]", "{broken"])
def test_load_config_rejects_invalid_json_or_non_object_root(tmp_path, payload):
    path = tmp_path / "invalid.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match="設定ファイル"):
        config.load_config(path)
