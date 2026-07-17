from __future__ import annotations

from types import SimpleNamespace

import pytest

from uid_pal_editor.catalog import load_game_data_catalog
from uid_pal_editor.config import ToolConfig
from uid_pal_editor.maximization import (
    maximize_export_payload,
    maximize_pal_snapshot,
)
from uid_pal_editor.properties import WORK_SUITABILITY_ORDER


INSTANCE = "26622A324BB668A32B9113913BF0AE09"
OTHER_INSTANCE = "36622A324BB668A32B9113913BF0AE09"


class _Catalog:
    max_level = 3
    max_pal_exp = 300
    pal_exp_totals = {1: 0, 2: 100, 3: 300}
    active_skill_ids = frozenset(
        {
            "FireBall",
            "EPalWazaID::IceMissile",
            "FutureHarmlessLookingTechnique",
            "Human_AssaultRifle",
            "Unique_TestPal_Internal",
            "Unique_OtherPal_Blast",
            "Weapon_Use",
        }
    )
    safe_universal_active_skill_ids = frozenset({"FireBall", "IceMissile"})
    passive_skill_metadata = {}

    def pal_total_exp(self, level: int) -> int | None:
        return self.pal_exp_totals.get(level)

    def character_data(self, _value: str):
        return {
            "stats": {"hp": 100, "shot_attack": 100, "defense": 100, "craft_speed": 100},
            "scaling": {"hp": 100, "attack": 100, "defense": 100},
            "friendship_hp": 0,
            "friendship_shotattack": 0,
            "friendship_defense": 0,
        }

    def passive_data(self, _value: str):
        return None

    def active_data(self, value: str):
        return {"name": value}

    def learnset(self, character_id: str):
        if character_id == "TestPal":
            return ({"WazaID": "EPalWazaID::Unique_TestPal_Blast"},)
        return ()


def _snapshot(instance_id: str = INSTANCE) -> dict:
    return {
        "pal_instance_id": instance_id,
        "instance_id": instance_id,
        "readonly": False,
        "readonly_fields": [
            "pal_instance_id",
            "instance_id",
            "owner_uid",
            "max_hp",
            "attack",
            "defense",
            "work_speed",
        ],
        "character_id": "TestPal",
        "level": 1,
        "exp": 0,
        "hp": 10,
        "hp_iv": 1,
        "melee_iv": 2,
        "attack_iv": 3,
        "defense_iv": 4,
        "condensation_rank": 1,
        "soul_hp": 0,
        "soul_attack": 0,
        "soul_defense": 0,
        "soul_work_speed": 0,
        "awakening": False,
        "friendship_points": 0,
        "passive_skills": [],
        "active_skills": ["EPalWazaID::FireBall"],
        "mastered_skills": [],
    }


def _config() -> ToolConfig:
    return ToolConfig(
        max_level=3,
        max_exp=300,
        max_hp=1_000_000,
        max_iv=100,
        max_soul_rank=20,
        max_condensation_rank=5,
        max_friendship_points=250_000,
    )


def test_maximize_snapshot_uses_verified_caps_and_safe_learnable_skills() -> None:
    result, summary = maximize_pal_snapshot(
        _snapshot(),
        config=_config(),
        catalog=_Catalog(),
    )

    assert result["level"] == 3
    assert result["exp"] == 300
    assert result["hp_iv"] == 100
    assert result["melee_iv"] == 100
    assert result["attack_iv"] == 100
    assert result["defense_iv"] == 100
    assert result["condensation_rank"] == 5
    assert tuple(result["work_suitability"]) == WORK_SUITABILITY_ORDER
    assert set(result["work_suitability"].values()) == {10}
    assert result["soul_hp"] == 20
    assert result["soul_attack"] == 20
    assert result["soul_defense"] == 20
    assert result["soul_work_speed"] == 20
    assert result["awakening"] is True
    assert result["friendship_points"] == 200_000
    assert result["mastered_skills"] == [
        "EPalWazaID::FireBall",
        "EPalWazaID::IceMissile",
        "EPalWazaID::Unique_TestPal_Blast",
    ]
    assert "EPalWazaID::Human_AssaultRifle" not in result["mastered_skills"]
    assert "EPalWazaID::Unique_TestPal_Internal" not in result["mastered_skills"]
    assert (
        "EPalWazaID::FutureHarmlessLookingTechnique"
        not in result["mastered_skills"]
    )
    assert result["active_skills"] == ["EPalWazaID::FireBall"]
    assert result["passive_skills"] == []
    assert result["hp"] > 10
    assert summary.learned_skill_count == 3
    assert summary.work_suitability_count == 13
    assert summary.maximized_work_suitability is True
    assert summary.derived_stats["max_hp"] == result["hp"]
    assert isinstance(summary.derived_stats["attack"], int)
    assert isinstance(summary.derived_stats["defense"], int)
    assert isinstance(summary.derived_stats["work_speed"], int)


def test_maximize_clamps_custom_soul_cap_to_game_limit() -> None:
    config = _config()
    config.max_soul_rank = 99

    result, _ = maximize_pal_snapshot(_snapshot(), config=config, catalog=_Catalog())

    assert result["soul_hp"] == 20
    assert result["soul_attack"] == 20
    assert result["soul_defense"] == 20
    assert result["soul_work_speed"] == 20


def test_maximize_uses_fixed_work_cap_even_if_custom_config_is_lower() -> None:
    config = _config()
    config.max_work_suitability_rank = 1

    result, summary = maximize_pal_snapshot(
        _snapshot(), config=config, catalog=_Catalog()
    )

    assert result["work_suitability"] == {
        work_type: 10 for work_type in WORK_SUITABILITY_ORDER
    }
    assert summary.work_suitability_count == 13
    assert summary.maximized_work_suitability is True


def test_maximize_reports_readonly_work_suitability_without_overwriting() -> None:
    snapshot = _snapshot()
    snapshot["work_suitability"] = {work_type: 0 for work_type in WORK_SUITABILITY_ORDER}
    snapshot["readonly_fields"].append("work_suitability")

    result, summary = maximize_pal_snapshot(
        snapshot, config=_config(), catalog=_Catalog()
    )

    assert result["work_suitability"] == snapshot["work_suitability"]
    assert "work_suitability" in summary.skipped_fields
    assert summary.work_suitability_count == 0
    assert summary.maximized_work_suitability is False


def test_maximize_fails_closed_when_universal_allowlist_is_missing() -> None:
    catalog = _Catalog()
    catalog.safe_universal_active_skill_ids = ()

    result, _ = maximize_pal_snapshot(_snapshot(), config=_config(), catalog=catalog)

    # The equipped skill stays equipped but is not newly copied into mastered
    # without compatibility evidence. The species' audited learnset remains;
    # the complete active catalog never becomes an implicit allowlist.
    assert result["active_skills"] == ["EPalWazaID::FireBall"]
    assert result["mastered_skills"] == [
        "EPalWazaID::Unique_TestPal_Blast",
    ]


def test_maximize_does_not_copy_restricted_equipped_skills_into_mastered() -> None:
    snapshot = _snapshot()
    snapshot["active_skills"] = [
        "EPalWazaID::Unique_OtherPal_Blast",
        "EPalWazaID::Weapon_Use",
        "EPalWazaID::FutureEquippedOnly",
    ]
    snapshot["mastered_skills"] = ["LegacyMasteredOnly"]

    result, summary = maximize_pal_snapshot(
        snapshot,
        config=_config(),
        catalog=_Catalog(),
    )

    assert result["active_skills"] == snapshot["active_skills"]
    assert result["mastered_skills"] == [
        "LegacyMasteredOnly",
        "EPalWazaID::FireBall",
        "EPalWazaID::IceMissile",
        "EPalWazaID::Unique_TestPal_Blast",
    ]
    assert summary.learned_skill_count == 4


def test_maximize_preserves_existing_mastered_skill_spelling() -> None:
    snapshot = _snapshot()
    snapshot["mastered_skills"] = ["Unique_OtherPal_Blast"]

    result, _ = maximize_pal_snapshot(
        snapshot,
        config=_config(),
        catalog=_Catalog(),
    )

    assert result["mastered_skills"][0] == "Unique_OtherPal_Blast"
    assert result["mastered_skills"].count("Unique_OtherPal_Blast") == 1


def test_real_catalog_blue_sky_dragon_keeps_yeti_and_weapon_use_equipped_only() -> None:
    catalog = load_game_data_catalog()
    snapshot = _snapshot()
    snapshot["character_id"] = "BlueSkyDragon"
    snapshot["active_skills"] = [
        "EPalWazaID::Unique_Yeti_Grass_GrassBall",
        "EPalWazaID::Weapon_Use",
    ]
    snapshot["mastered_skills"] = []

    result, _ = maximize_pal_snapshot(
        snapshot,
        config=_config(),
        catalog=catalog,
    )

    allowed = {
        value.rsplit("::", 1)[-1].casefold()
        for value in catalog.active_skill_ids_for_character("BlueSkyDragon")
    }
    restricted = {
        "unique_yeti_grass_grassball",
        "weapon_use",
    }
    assert restricted.isdisjoint(allowed)
    assert all(catalog.is_known_active(value) for value in snapshot["active_skills"])
    assert result["active_skills"] == snapshot["active_skills"]
    mastered_identities = {
        value.rsplit("::", 1)[-1].casefold()
        for value in result["mastered_skills"]
    }
    assert restricted.isdisjoint(mastered_identities)


@pytest.mark.parametrize(
    ("before", "after"),
    [(250_000, 250_000), (219_188, 219_188), (199_999, 200_000)],
)
def test_maximize_never_reduces_existing_effective_max_friendship(before, after):
    snapshot = _snapshot()
    snapshot["friendship_points"] = before

    result, _ = maximize_pal_snapshot(snapshot, config=_config(), catalog=_Catalog())

    assert result["friendship_points"] == after


def test_maximize_payload_changes_only_the_selected_pal() -> None:
    selected = _snapshot()
    protected = _snapshot(OTHER_INSTANCE)
    payload = {"schema_version": 1, "pals": [selected, protected]}

    result, summary = maximize_export_payload(
        payload,
        INSTANCE,
        config=_config(),
        catalog=_Catalog(),
    )

    assert result["pals"][0]["level"] == 3
    assert result["pals"][1] == protected
    assert payload["pals"][0] == selected
    assert summary.instance_id == INSTANCE


def test_maximize_rejects_readonly_pal() -> None:
    snapshot = _snapshot()
    snapshot["readonly"] = True

    with pytest.raises(ValueError, match="読取専用"):
        maximize_pal_snapshot(snapshot, config=_config(), catalog=_Catalog())
