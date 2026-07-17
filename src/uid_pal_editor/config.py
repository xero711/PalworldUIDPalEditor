from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any


TOOL_NAME = "パルワールド UID パルエディター"
TOOL_VERSION = "2.3.3"
DEFAULT_TARGET_UID = "UID01234567000000000000000000000000"
MAX_NEW_FRIENDSHIP_POINTS = 250_000
# Verified build 24181105's level-80 Pal EXP threshold. Runtime validation must prefer
# the verified catalog table; this is only the fail-safe standalone default.
DEFAULT_MAX_PAL_EXP = 144_829_235
SIGNED_INT64_MAX = 9_223_372_036_854_775_807
FIXED_POINT_SCALE = 1_000
ABSOLUTE_MAX_DUPLICATE_COUNT = 960
# HP is stored as FixedPoint64 with three decimal places.  The real gameplay
# ceiling is enforced by the character-specific formula in ``game_limits``;
# this fallback only represents the exact serialization capacity so a future
# legitimate Pal is not rejected by the earlier static value of 120,000.
DEFAULT_MAX_HP = SIGNED_INT64_MAX // FIXED_POINT_SCALE


@dataclass(slots=True)
class ToolConfig:
    """User-adjustable limits used before a save is ever serialized."""

    max_level: int = 80
    max_iv: int = 100
    max_soul_rank: int = 20
    max_condensation_rank: int = 5
    max_work_suitability_rank: int = 10
    # Keep one bulk operation bounded even when a future save declares a very
    # large PalBox.  The actual free-slot count is checked independently.
    max_duplicate_count: int = 100
    # The bundled rank table ends at 200,000 while the audited live 1.0 save
    # contains legitimate values through 250,000.  Existing higher values are
    # preserved unchanged, but a new edit cannot exceed this configurable cap.
    max_friendship_points: int = MAX_NEW_FRIENDSHIP_POINTS
    max_exp: int = DEFAULT_MAX_PAL_EXP
    max_hp: int = DEFAULT_MAX_HP
    # Attack, defense, and work speed are derived by Palworld 1.0 and absent
    # from normal Pal save records.  They intentionally have no writable
    # config limits; the UI should expose calculated values as read-only.
    allow_unknown_character_ids: bool = False
    allow_unknown_passive_skills: bool = False
    allow_unknown_active_skills: bool = False
    # Fail closed: same-guild worker containers prove shared access, not that a
    # specific player captured the Pal.  Advanced users may opt in to viewing
    # those candidates, which remain read-only throughout the edit pipeline.
    include_inferred_base_workers: bool = False
    require_server_stopped_for_save: bool = True
    verify_round_trip_before_replace: bool = True
    require_catalog_build_match_for_save: bool = True

    def validate(self) -> None:
        numeric_limits = {
            "max_level": self.max_level,
            "max_iv": self.max_iv,
            "max_soul_rank": self.max_soul_rank,
            "max_condensation_rank": self.max_condensation_rank,
            "max_work_suitability_rank": self.max_work_suitability_rank,
            "max_duplicate_count": self.max_duplicate_count,
            "max_friendship_points": self.max_friendship_points,
            "max_exp": self.max_exp,
            "max_hp": self.max_hp,
        }
        for name, value in numeric_limits.items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f"{name}は1以上の整数である必要があります")
        boolean_options = {
            "allow_unknown_character_ids": self.allow_unknown_character_ids,
            "allow_unknown_passive_skills": self.allow_unknown_passive_skills,
            "allow_unknown_active_skills": self.allow_unknown_active_skills,
            "include_inferred_base_workers": self.include_inferred_base_workers,
            "require_server_stopped_for_save": self.require_server_stopped_for_save,
            "verify_round_trip_before_replace": self.verify_round_trip_before_replace,
            "require_catalog_build_match_for_save": (
                self.require_catalog_build_match_for_save
            ),
        }
        for name, value in boolean_options.items():
            if not isinstance(value, bool):
                raise ValueError(f"{name}はJSONの真偽値で指定してください")
        if self.max_exp > SIGNED_INT64_MAX:
            raise ValueError("max_expが符号付きInt64の上限を超えています")
        if self.max_friendship_points > MAX_NEW_FRIENDSHIP_POINTS:
            raise ValueError(
                "max_friendship_pointsが新規編集時の安全上限を超えています"
                f"（上限: {MAX_NEW_FRIENDSHIP_POINTS}）"
            )
        if self.max_duplicate_count > ABSOLUTE_MAX_DUPLICATE_COUNT:
            raise ValueError(
                "max_duplicate_countが一括処理の絶対安全上限を超えています"
                f"（上限: {ABSOLUTE_MAX_DUPLICATE_COUNT}）"
            )
        if not self.require_catalog_build_match_for_save:
            raise ValueError(
                "require_catalog_build_match_for_saveは無効にできません。"
                "カタログ／ビルド検証は安全のため常に実行されます"
            )
        if self.max_hp * FIXED_POINT_SCALE > SIGNED_INT64_MAX:
            raise ValueError(
                "max_hpがPalworldのFixedPoint64／Int64で表現できる上限を超えています"
            )

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> "ToolConfig":
        known = {item.name for item in fields(cls)}
        config = cls(**{key: item for key, item in value.items() if key in known})
        config.validate()
        return config

    def to_mapping(self) -> dict[str, Any]:
        return asdict(self)


def load_config(path: str | Path | None = None) -> ToolConfig:
    if path is None:
        bundle_root = getattr(sys, "_MEIPASS", None)
        if bundle_root:
            external = Path(sys.executable).resolve().parent / "uid_pal_editor_config.json"
            path = (
                external
                if external.is_file()
                else Path(bundle_root) / "uid_pal_editor_config.json"
            )
        else:
            path = Path(__file__).resolve().parents[2] / "uid_pal_editor_config.json"
    config_path = Path(path)
    if not config_path.is_file():
        return ToolConfig()
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"設定ファイルを読み込めません: {config_path}。"
            "JSONの構文とファイルへのアクセス権を確認してください"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError(
            f"設定ファイルのルートはオブジェクト形式である必要があります: {config_path}"
        )
    return ToolConfig.from_mapping(payload)


def write_default_config(path: str | Path) -> Path:
    config_path = Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(ToolConfig().to_mapping(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return config_path
