from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts" / "scrs"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audit_game_data_pak as audit


def _write_table(path: Path, rows: list[tuple[str, dict[str, object]]]) -> None:
    data = {
        "Exports": [
            {
                "Table": {
                    "Data": [
                        {
                            "Name": name,
                            "Value": [
                                {"Name": key, "Value": value, "$type": "TestProperty"}
                                for key, value in values.items()
                            ],
                        }
                        for name, values in rows
                    ]
                }
            }
        ]
    }
    path.write_text(json.dumps(data), encoding="utf-8")


def test_load_uasset_datatable_preserves_order_and_normalises_textual_zero(
    tmp_path: Path,
) -> None:
    source = tmp_path / "table.json"
    _write_table(
        source,
        [
            ("RowB", {"Integer": 7, "FloatZero": "+0"}),
            ("RowA", {"Nested": ["-0", {"Value": "+0"}]}),
        ],
    )

    assert audit.load_uasset_datatable(source) == [
        ("RowB", {"Integer": 7, "FloatZero": 0.0}),
        ("RowA", {"Nested": [0.0, {"Value": 0.0}]}),
    ]


def test_build_learnset_removes_game_source_whitespace_and_keeps_order() -> None:
    level_rows = [
        (
            "Pal001",
            {
                "PalID": "BOSS_WingGolem_Fire",
                "WazaID": "EPalWazaID::FlareArrow",
                "Level": 1,
            },
        )
    ]
    egg_rows = [
        (
            "1",
            {
                "PalID": "BOSS_WingGolem _Fire",
                "WazaID": "EPalWazaID::DarkLaser",
            },
        )
    ]

    assert audit.build_learnset(level_rows, egg_rows) == {
        "BOSS_WingGolem_Fire": [
            {
                "WazaID": "EPalWazaID::FlareArrow",
                "source": "levelup",
                "level": 1,
            },
            {"WazaID": "EPalWazaID::DarkLaser", "source": "egg"},
        ]
    }


def test_build_active_skills_skips_disabled_rows_and_maps_editable_fields() -> None:
    rows = [
        (
            "NewRow_1",
            {
                "WazaType": "EPalWazaID::DisabledSkill",
                "DisabledData": True,
            },
        ),
        (
            "NewRow_2",
            {
                "WazaType": "EPalWazaID::AirCanon",
                "Element": "EPalElementType::Normal",
                "Power": 40,
                "DisplayPower": 40,
                "CoolTime": 2.0,
                "MinRange": 500,
                "MaxRange": 4000,
                "MaxHeightDiff": 9999,
                "EffectType1": "EPalAdditionalEffectType::None",
                "EffectValue1": 0,
                "EffectType2": "EPalAdditionalEffectType::None",
                "EffectValue2": 0,
                "ForceRagdollSize": "EPalSizeType::None",
                "Strength": "EPalWazaStrength::Weak",
                "bIsWeaponDamage": False,
                "bIsExplosionDamage": False,
                "CameraShake": "EPalPlayerDamageCameraShakeCategory::Waza_S",
            },
        ),
    ]

    skills = audit.build_active_skills(rows)

    assert set(skills) == {"AirCanon"}
    assert skills["AirCanon"] == {
        "asset": "AirCanon",
        "element": "Normal",
        "power": 40,
        "display_power": 40,
        "cooldown": 2.0,
        "category": "AirCanon",
        "min_range": 500,
        "max_range": 4000,
        "max_height_diff": 9999,
        "effect_type_1": "None",
        "effect_value_1": 0,
        "effect_type_2": "None",
        "effect_value_2": 0,
        "force_ragdoll_size": "EPalSizeType::None",
        "strength": "EPalWazaStrength::Weak",
        "is_weapon_damage": False,
        "is_explosion_damage": False,
        "camera_shake": "EPalPlayerDamageCameraShakeCategory::Waza_S",
    }


def test_build_friendship_table_keeps_public_key_spelling() -> None:
    assert audit.build_friendship_table(
        [("Friendship_Rank_1", {"FriendShipRank": 1, "RequiredPoint": 10})]
    ) == {
        "Friendship_Rank_1": {"FriendshipRank": 1, "RequiredPoint": 10}
    }


def test_float32_and_rounded_catalog_values_compare_equal() -> None:
    assert audit.values_equal(3.799999952316284, 3.8)
    assert not audit.values_equal(3.79, 3.8)


def test_read_appmanifest_finds_build_and_main_depot_manifest(tmp_path: Path) -> None:
    appmanifest = tmp_path / "appmanifest_2394010.acf"
    appmanifest.write_text(
        '"AppState"\n{\n'
        '\t"buildid" "24181105"\n'
        '\t"InstalledDepots"\n\t{\n'
        '\t\t"2394011"\n\t\t{\n'
        '\t\t\t"manifest" "959286178212427927"\n'
        "\t\t}\n\t}\n}\n",
        encoding="utf-8",
    )

    assert audit.read_appmanifest(appmanifest) == (
        "24181105",
        "959286178212427927",
    )
