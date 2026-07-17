"""Read-only PalServer world and player discovery.

Discovery is deliberately separate from :class:`uid_pal_editor.session.SaveSession`.
It never creates, changes, or removes save files.  A caller can therefore populate
the GUI's world and player pickers first, then hand the selected ``Level.sav`` and
canonical player UID to the existing backed-up session-opening path.

World enumeration is fixed-depth.  Palworld's own ``backup`` tree and this tool's
``tool_backups`` tree can contain perfectly valid copies of ``Level.sav``; a
recursive search would make those stale copies look like live worlds.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from .identifiers import ZERO_UID, normalize_uid, try_normalize_uid
from .properties import character_parameter, property_scalar, unreal_ticks_to_iso


_PLAYER_SAVE_RE = re.compile(r"^(?P<uid>[0-9A-Fa-f]{32})\.sav$")
_EXCLUDED_SAVE_TREE_NAMES = frozenset(
    {"backup", "backups", "tool_backups"}
)
_SYSTEM_PLAYER_UID = "0" * 31 + "1"
_UINT64_MAX = 2**64 - 1
_STEAM_ID_FIELDS = ("SteamID64", "SteamId64", "SteamID", "SteamId")
_ACCOUNT_ID_FIELDS = ("PsnAccountId", "PlatformAccountId", "EOSProductUserId")
_PLATFORM_NAMES = {
    "EPalPlayerPlatform::Steam": "Steam",
    "EPalPlayerPlatform::PS5": "PlayStation 5",
    "EPalPlayerPlatform::Xbox": "Xbox",
    "EPalPlayerPlatform::MicrosoftStore": "Microsoft Store",
    "EPalPlayerPlatform::Epic": "Epic Games",
}
_SOURCE_ORDER = {
    "guild": 0,
    "independent_guild": 1,
    "character": 2,
    "player_file": 3,
}


class DiscoveryError(ValueError):
    """Raised when the requested discovery starting path is invalid."""


@dataclass(frozen=True, slots=True)
class WorldInfo:
    """One active world directly below a Palworld ``SaveGames`` profile."""

    world_id: str
    world_name: str
    save_folder: Path
    level_path: Path
    display_label: str
    profile_id: str | None = None
    modified_ns: int = 0
    level_size: int = 0
    player_file_count: int = 0
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlayerInfo:
    """Merged read-only identity for one canonical Palworld player UID."""

    uid: str
    name: str
    display_label: str
    source: str
    sources: tuple[str, ...]
    missing_player_save: bool
    player_save_path: Path | None = None
    level: int | None = None
    guild_id: str | None = None
    guild_name: str | None = None
    last_online_real_time: int | None = None
    role: int | None = None
    is_guild_admin: bool = False
    system_candidate: bool = False
    warnings: tuple[str, ...] = ()
    platform: str | None = None
    platform_raw: str | None = None
    steam_id64: str | None = None
    account_id: str | None = None
    account_id_type: str | None = None
    player_save_uid: str | None = None
    player_save_uid_matches: bool | None = None
    player_last_online_time: int | None = None
    player_last_online_iso: str | None = None
    identity_warnings: tuple[str, ...] = ()

    @property
    def canonical_uid(self) -> str:
        """Explicit alias documenting that :attr:`uid` is uppercase 32-hex."""

        return self.uid

    @property
    def has_player_save(self) -> bool:
        return not self.missing_player_save


@dataclass(frozen=True, slots=True)
class PlayerSaveIdentity:
    """Allowlisted, read-only identity metadata from one decoded Player.sav."""

    expected_uid: str
    save_uid: str | None
    uid_matches: bool
    platform: str | None = None
    platform_raw: str | None = None
    steam_id64: str | None = None
    account_id: str | None = None
    account_id_type: str | None = None
    last_online_time: int | None = None
    last_online_iso: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(slots=True)
class _PlayerBuilder:
    uid: str
    name: str = ""
    name_priority: int = -1
    level: int | None = None
    guild_id: str | None = None
    guild_name: str | None = None
    last_online_real_time: int | None = None
    role: int | None = None
    is_guild_admin: bool = False
    player_save_path: Path | None = None
    sources: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def merge_name(self, value: Any, *, priority: int, source: str) -> None:
        if not isinstance(value, str):
            return
        candidate = value.strip()
        if not candidate:
            return
        if self.name and self.name.casefold() != candidate.casefold():
            self.warn(
                f"プレイヤー名が競合しています: {self.name!r} / {candidate!r} "
                f"（{source}）"
            )
        if priority > self.name_priority:
            self.name = candidate
            self.name_priority = priority

    def merge_guild(
        self, guild_id: str | None, guild_name: Any, *, source: str
    ) -> None:
        if guild_id:
            if self.guild_id and self.guild_id != guild_id:
                self.warn(
                    f"ギルドIDが競合しています: {self.guild_id} / {guild_id} "
                    f"（{source}）"
                )
            elif not self.guild_id:
                self.guild_id = guild_id
        if isinstance(guild_name, str) and guild_name.strip():
            candidate = guild_name.strip()
            if self.guild_name and self.guild_name.casefold() != candidate.casefold():
                self.warn(
                    f"ギルド名が競合しています: {self.guild_name!r} / "
                    f"{candidate!r}（{source}）"
                )
            elif not self.guild_name:
                self.guild_name = candidate


def _resolved_existing_path(path: str | Path) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.exists():
        raise DiscoveryError(f"検索先が存在しません: {candidate}")
    return candidate.resolve(strict=True)


def find_palserver_root(path: str | Path) -> Path | None:
    """Find a PalServer root at ``path`` or one of its ancestors.

    The marker is intentionally structural rather than executable-based: a
    server may have been copied or upgraded while its save tree remains valid.
    """

    try:
        candidate = _resolved_existing_path(path)
    except (DiscoveryError, OSError):
        return None
    if candidate.is_file():
        candidate = candidate.parent
    for ancestor in (candidate, *candidate.parents):
        if (ancestor / "Pal" / "Saved" / "SaveGames").is_dir():
            return ancestor
    return None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _direct_child_directories(root: Path) -> list[Path]:
    resolved_root = root.resolve(strict=True)
    result: list[Path] = []
    try:
        entries = sorted(
            root.iterdir(), key=lambda item: (item.name.casefold(), item.name)
        )
    except OSError:
        return result
    for entry in entries:
        if entry.name.casefold() in _EXCLUDED_SAVE_TREE_NAMES:
            continue
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
            resolved = entry.resolve(strict=True)
        except OSError:
            continue
        if _inside(resolved, resolved_root):
            result.append(resolved)
    return result


def _find_level_file(save_folder: Path) -> Path | None:
    candidate = save_folder / "Level.sav"
    return candidate.resolve(strict=True) if candidate.is_file() else None


def _savegames_root_from_path(path: Path) -> Path | None:
    candidates = (
        path / "Pal" / "Saved" / "SaveGames",
        path / "Saved" / "SaveGames",
        path / "SaveGames",
    )
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve(strict=True)
    if path.name.casefold() == "savegames" and path.is_dir():
        return path.resolve(strict=True)
    server_root = find_palserver_root(path)
    if server_root is not None:
        return (server_root / "Pal" / "Saved" / "SaveGames").resolve(strict=True)
    return None


def _decoded_properties(decoded: Any) -> Mapping[str, Any]:
    gvas = getattr(decoded, "gvas", None)
    properties = getattr(gvas, "properties", None)
    if isinstance(properties, Mapping):
        return properties
    properties = getattr(decoded, "properties", None)
    if isinstance(properties, Mapping):
        return properties
    if isinstance(decoded, Mapping):
        nested = decoded.get("properties")
        return nested if isinstance(nested, Mapping) else decoded
    return {}


def _strict_player_save_files(save_folder: Path) -> dict[str, Path]:
    players = save_folder / "Players"
    if not players.is_dir():
        return {}
    try:
        resolved_players = players.resolve(strict=True)
        entries = sorted(
            players.iterdir(), key=lambda item: (item.name.casefold(), item.name)
        )
    except OSError:
        return {}

    result: dict[str, Path] = {}
    for entry in entries:
        match = _PLAYER_SAVE_RE.fullmatch(entry.name)
        if match is None:
            continue
        try:
            if not entry.is_file() or entry.is_symlink():
                continue
            resolved = entry.resolve(strict=True)
        except OSError:
            continue
        if not _inside(resolved, resolved_players):
            continue
        uid = try_normalize_uid(match.group("uid"))
        if uid is None or uid == ZERO_UID:
            continue
        # On a case-sensitive share two differently-cased names could map to
        # one UID.  Deterministically retain the first strict primary file.
        result.setdefault(uid, resolved)
    return result


def _world_info(save_folder: Path, *, profile_id: str | None) -> WorldInfo:
    folder = save_folder.resolve(strict=True)
    level_path = _find_level_file(folder)
    if level_path is None:
        raise DiscoveryError(f"Level.savが存在しません: {folder}")

    world_id = folder.name
    warnings: list[str] = []
    meta = folder / "LevelMeta.sav"
    if meta.is_file():
        # Initial GUI discovery occurs before an opening backup exists.  Do
        # not decode even the small metadata save here; names are read only by
        # the explicit, backed-up world-loading workflow.
        warnings.append("安全なワールド検索ではLevelMeta.savのメタデータを読み込みませんでした")
    else:
        warnings.append("LevelMeta.savが見つかりません")
    stat = level_path.stat()
    return WorldInfo(
        world_id=world_id,
        world_name=world_id,
        save_folder=folder,
        level_path=level_path,
        display_label=world_id,
        profile_id=profile_id,
        modified_ns=stat.st_mtime_ns,
        level_size=stat.st_size,
        player_file_count=len(_strict_player_save_files(folder)),
        warnings=tuple(warnings),
    )


def discover_worlds(path: str | Path) -> list[WorldInfo]:
    """Discover live worlds without recursively entering backup trees."""

    start = _resolved_existing_path(path)
    if start.is_file():
        if start.name.casefold() != "level.sav":
            raise DiscoveryError(f"Level.savを指定してください。指定値: {start}")
        return [_world_info(start.parent, profile_id=start.parent.parent.name)]

    direct_level = _find_level_file(start)
    if direct_level is not None:
        return [_world_info(start, profile_id=start.parent.name)]

    # A direct child of SaveGames is a profile (normally ``0``).  Handle it
    # before locating the containing server root so the requested scope stays
    # narrow.
    if start.parent.name.casefold() == "savegames":
        world_folders = _direct_child_directories(start)
        return [
            _world_info(folder, profile_id=start.name)
            for folder in world_folders
            if _find_level_file(folder) is not None
        ]

    savegames = _savegames_root_from_path(start)
    if savegames is None:
        return []

    worlds: list[WorldInfo] = []
    seen: set[Path] = set()
    for profile in _direct_child_directories(savegames):
        for folder in _direct_child_directories(profile):
            if folder in seen or _find_level_file(folder) is None:
                continue
            seen.add(folder)
            worlds.append(_world_info(folder, profile_id=profile.name))
    worlds.sort(
        key=lambda item: (item.display_label.casefold(), item.world_id.casefold())
    )
    return worlds


def _payload(value: Any) -> Any:
    return value.get("value") if isinstance(value, Mapping) and "value" in value else value


def _mapping_payload(value: Any) -> Mapping[str, Any]:
    value = _payload(value)
    return value if isinstance(value, Mapping) else {}


def _array_payload(value: Any) -> list[Any]:
    value = _payload(value)
    if isinstance(value, Mapping):
        value = value.get("values", [])
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def _world_data(level_data: Any) -> Mapping[str, Any]:
    if level_data is None:
        return {}
    properties = _decoded_properties(level_data)
    world = _mapping_payload(properties.get("worldSaveData"))
    return world if world else properties


def _canonical_saved_uid(value: Any) -> str | None:
    normalized = try_normalize_uid(value)
    return normalized if normalized and normalized != ZERO_UID else None


def _append_unique_warning(warnings: list[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)


def _decimal_uint64(value: Any) -> str | None:
    """Return an unsigned 64-bit scalar as decimal text.

    ``bool`` is deliberately rejected even though it is an ``int`` subclass.
    Decimal strings are accepted so a JSON-style decoder does not have to
    preserve the exact Python numeric representation.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip(), 10)
    else:
        return None
    if not 0 <= number <= _UINT64_MAX:
        return None
    return str(number)


def _steam_id64(value: Any) -> str | None:
    candidate = _decimal_uint64(value)
    # A SteamID64 for an individual account is a 17 digit value in Steam's
    # public universe.  This check prevents unrelated UInt64 fields from being
    # presented as an account identity.
    if candidate is None or len(candidate) != 17 or not candidate.startswith("7656"):
        return None
    return candidate


def _account_identifier(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value) if 0 <= value <= _UINT64_MAX else None
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > 256:
        return None
    if any(ord(character) < 32 or ord(character) == 127 for character in candidate):
        return None
    # Numeric text must still fit the UInt64 representation used by current
    # saves, but preserve leading zeros because future platform identifiers may
    # treat them as significant.
    if candidate.isdigit() and int(candidate, 10) > _UINT64_MAX:
        return None
    return candidate


def _allowlisted_identifier(
    save_data: Mapping[str, Any],
    fields: Sequence[str],
    validator: Callable[[Any], str | None],
    warnings: list[str],
    *,
    label: str,
) -> tuple[str | None, str | None]:
    """Read one direct allowlisted identity field, never a recursive match."""

    selected_value: str | None = None
    selected_field: str | None = None
    for field_name in fields:
        if field_name not in save_data:
            continue
        candidate = validator(property_scalar(save_data[field_name]))
        if candidate is None:
            _append_unique_warning(
                warnings,
                f"{field_name} は有効な{label}ではないため無視しました",
            )
            continue
        if selected_value is None:
            selected_value = candidate
            selected_field = field_name
        elif selected_value != candidate:
            _append_unique_warning(
                warnings,
                f"{label}が競合しています: {selected_field}={selected_value} / "
                f"{field_name}={candidate}",
            )
    return selected_value, selected_field


def extract_player_save_identity(
    decoded_player: Any, expected_uid: Any
) -> PlayerSaveIdentity:
    """Extract direct, allowlisted identity metadata from decoded ``Player.sav``.

    Palworld player UIDs are *not* reversible Steam identifiers.  Consequently
    this function reports a SteamID64 only when one of the explicit Steam ID
    fields is actually present in ``SaveData``.  Nested lookalike fields are
    ignored intentionally.
    """

    expected = normalize_uid(expected_uid)
    warnings: list[str] = []
    properties = _decoded_properties(decoded_player)
    save_data = _mapping_payload(properties.get("SaveData"))
    if not save_data:
        _append_unique_warning(
            warnings, "Player.sav に SaveData がないか、形式が不正です"
        )

    save_uid = _canonical_saved_uid(
        property_scalar(save_data.get("PlayerUId"))
        if "PlayerUId" in save_data
        else None
    )
    if save_uid is None:
        uid_matches = False
        _append_unique_warning(warnings, "SaveData.PlayerUId が見つかりません")
    else:
        uid_matches = save_uid == expected
        if not uid_matches:
            _append_unique_warning(
                warnings,
                f"PlayerUId がファイル名のUIDと一致しません: "
                f"期待値={expected} / 保存値={save_uid}",
            )

    platform: str | None = None
    platform_raw: str | None = None
    if "PlayerPlatform" in save_data:
        raw = property_scalar(save_data["PlayerPlatform"])
        if isinstance(raw, str) and raw.strip():
            platform_raw = raw.strip()
            platform = _PLATFORM_NAMES.get(
                platform_raw, platform_raw.rsplit("::", 1)[-1]
            )
        else:
            _append_unique_warning(
                warnings, "PlayerPlatform の型または値が不正なため無視しました"
            )

    steam_id64, _steam_field = _allowlisted_identifier(
        save_data,
        _STEAM_ID_FIELDS,
        _steam_id64,
        warnings,
        label="SteamID64",
    )
    account_id, account_id_type = _allowlisted_identifier(
        save_data,
        _ACCOUNT_ID_FIELDS,
        _account_identifier,
        warnings,
        label="プラットフォームアカウントID",
    )

    last_online_time: int | None = None
    last_online_iso: str | None = None
    if "LastOnlineDateTime" in save_data:
        raw_last_online = property_scalar(save_data["LastOnlineDateTime"])
        if (
            isinstance(raw_last_online, int)
            and not isinstance(raw_last_online, bool)
            and raw_last_online >= 0
        ):
            last_online_time = raw_last_online
            last_online_iso = unreal_ticks_to_iso(raw_last_online)
            if last_online_iso is None:
                _append_unique_warning(
                    warnings,
                    "LastOnlineDateTime は日時として表現できる範囲外です",
                )
        else:
            _append_unique_warning(
                warnings, "LastOnlineDateTime の型または値が不正なため無視しました"
            )

    return PlayerSaveIdentity(
        expected_uid=expected,
        save_uid=save_uid,
        uid_matches=uid_matches,
        platform=platform,
        platform_raw=platform_raw,
        steam_id64=steam_id64,
        account_id=account_id,
        account_id_type=account_id_type,
        last_online_time=last_online_time,
        last_online_iso=last_online_iso,
        warnings=tuple(warnings),
    )


def _canonical_group_id(
    entry: Mapping[str, Any], raw: Mapping[str, Any]
) -> str | None:
    group_id = _canonical_saved_uid(raw.get("group_id"))
    if group_id:
        return group_id
    key = entry.get("key")
    if isinstance(key, Mapping):
        key = property_scalar(key.get("ID", key))
    return _canonical_saved_uid(key)


def _optional_int(value: Any) -> int | None:
    value = property_scalar(value)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _builder(
    builders: dict[str, _PlayerBuilder], uid_value: Any
) -> _PlayerBuilder | None:
    uid = _canonical_saved_uid(uid_value)
    if uid is None:
        return None
    return builders.setdefault(uid, _PlayerBuilder(uid=uid))


def _merge_group_players(
    world: Mapping[str, Any], builders: dict[str, _PlayerBuilder]
) -> None:
    for entry in _array_payload(world.get("GroupSaveDataMap")):
        if not isinstance(entry, Mapping):
            continue
        value = entry.get("value")
        value = value if isinstance(value, Mapping) else {}
        raw = _mapping_payload(value.get("RawData"))
        if not raw:
            continue
        group_type = property_scalar(value.get("GroupType"), raw.get("group_type"))
        group_type = str(group_type or raw.get("group_type") or "")
        guild_id = _canonical_group_id(entry, raw)
        guild_name = raw.get("guild_name", raw.get("guild_name_2", raw.get("group_name")))

        if group_type == "EPalGroupType::Guild":
            roster_uids: set[str] = set()
            for player in _array_payload(raw.get("players")):
                if not isinstance(player, Mapping):
                    continue
                item = _builder(
                    builders,
                    player.get("player_uid", player.get("PlayerUId")),
                )
                if item is None:
                    continue
                roster_uids.add(item.uid)
                item.sources.add("guild")
                info = player.get("player_info")
                info = info if isinstance(info, Mapping) else {}
                item.merge_name(info.get("player_name"), priority=10, source="guild")
                item.merge_guild(guild_id, guild_name, source="guild")
                last_online = _optional_int(info.get("last_online_real_time"))
                if last_online is not None:
                    item.last_online_real_time = last_online
                role = _optional_int(player.get("role"))
                if role is not None:
                    item.role = role

            admin = _builder(builders, raw.get("admin_player_uid"))
            if admin is not None:
                admin.sources.add("guild")
                admin.is_guild_admin = True
                admin.merge_guild(guild_id, guild_name, source="guild admin")
                if admin.uid not in roster_uids:
                    admin.warn("Guild administrator is missing from the guild roster")

        elif group_type == "EPalGroupType::IndependentGuild":
            item = _builder(builders, raw.get("player_uid"))
            if item is None:
                continue
            item.sources.add("independent_guild")
            info = raw.get("player_info")
            info = info if isinstance(info, Mapping) else {}
            item.merge_name(
                info.get("player_name"), priority=10, source="independent guild"
            )
            item.merge_guild(guild_id, guild_name, source="independent guild")
            last_online = _optional_int(info.get("last_online_real_time"))
            if last_online is not None:
                item.last_online_real_time = last_online


def _merge_player_characters(
    world: Mapping[str, Any], builders: dict[str, _PlayerBuilder]
) -> None:
    for entry in _array_payload(world.get("CharacterSaveParameterMap")):
        if not isinstance(entry, Mapping):
            continue
        parameter = character_parameter(entry)
        if not parameter or not bool(
            property_scalar(parameter.get("IsPlayer"), False)
        ):
            continue
        key = entry.get("key")
        key = key if isinstance(key, Mapping) else {}
        item = _builder(builders, property_scalar(key.get("PlayerUId")))
        if item is None:
            continue
        item.sources.add("character")
        item.merge_name(
            property_scalar(parameter.get("NickName")),
            priority=20,
            source="player character",
        )
        level = _optional_int(parameter.get("Level"))
        if level is not None:
            item.level = level


def _coerce_save_folder(path: str | Path) -> Path:
    candidate = _resolved_existing_path(path)
    if candidate.is_file():
        if candidate.name.casefold() != "level.sav":
            raise DiscoveryError(
                f"ワールドフォルダーまたはLevel.savを指定してください。指定値: {candidate}"
            )
        return candidate.parent
    return candidate


def _source_tuple(sources: set[str]) -> tuple[str, ...]:
    return tuple(sorted(sources, key=lambda value: (_SOURCE_ORDER.get(value, 99), value)))


def enrich_players_from_backup(
    players: Sequence[PlayerInfo],
    backup_world_folder: str | Path,
    decoder: Callable[[Path], Any],
) -> list[PlayerInfo]:
    """Enrich existing player rows from strict files in an opened backup.

    The caller supplies the decoder so this read-only discovery module remains
    independent of the save codec and of backup/session creation.  Metadata is
    merged only when the direct ``SaveData.PlayerUId`` agrees with the row UID;
    a mismatched or malformed file can therefore never lend another account's
    platform identifiers to the selected player.
    """

    folder = _coerce_save_folder(backup_world_folder)
    backup_files = _strict_player_save_files(folder)
    enriched: list[PlayerInfo] = []

    for player in players:
        warnings = list(player.identity_warnings)
        try:
            uid = normalize_uid(player.uid)
        except (TypeError, ValueError):
            _append_unique_warning(
                warnings,
                f"プレイヤーUIDが不正なためPlayer.savを確認できません: {player.uid!r}",
            )
            enriched.append(replace(player, identity_warnings=tuple(warnings)))
            continue

        player_path = backup_files.get(uid)
        if player_path is None:
            _append_unique_warning(
                warnings,
                f"バックアップ内に対応するPlayer.savがありません: {uid}",
            )
            enriched.append(replace(player, identity_warnings=tuple(warnings)))
            continue

        try:
            decoded = decoder(player_path)
        except Exception as exc:  # isolate a corrupt player file from the roster
            _append_unique_warning(
                warnings,
                f"バックアップのPlayer.savを読み込めませんでした "
                f"({player_path.name}): {exc}",
            )
            enriched.append(replace(player, identity_warnings=tuple(warnings)))
            continue

        identity = extract_player_save_identity(decoded, uid)
        for warning in identity.warnings:
            _append_unique_warning(warnings, warning)

        common = {
            "player_save_uid": identity.save_uid,
            "player_save_uid_matches": identity.uid_matches,
            "identity_warnings": tuple(warnings),
        }
        if not identity.uid_matches:
            enriched.append(replace(player, **common))
            continue

        enriched.append(
            replace(
                player,
                platform=identity.platform,
                platform_raw=identity.platform_raw,
                steam_id64=identity.steam_id64,
                account_id=identity.account_id,
                account_id_type=identity.account_id_type,
                player_last_online_time=identity.last_online_time,
                player_last_online_iso=identity.last_online_iso,
                **common,
            )
        )
    return enriched


def discover_players(level_data: Any | None, save_folder: str | Path) -> list[PlayerInfo]:
    """Merge guild, player-character, and strict primary player-file evidence.

    Passing ``None`` for ``level_data`` intentionally performs a fast
    ``Players/*.sav``-only scan suitable for the GUI's initial world picker.
    """

    folder = _coerce_save_folder(save_folder)
    builders: dict[str, _PlayerBuilder] = {}
    if level_data is not None:
        world = _world_data(level_data)
        _merge_group_players(world, builders)
        _merge_player_characters(world, builders)

    for uid, player_path in _strict_player_save_files(folder).items():
        item = builders.setdefault(uid, _PlayerBuilder(uid=uid))
        item.sources.add("player_file")
        item.player_save_path = player_path

    result: list[PlayerInfo] = []
    for uid, item in builders.items():
        sources = _source_tuple(item.sources)
        name = item.name or f"不明なユーザー ({uid[:8]})"
        first = name + (f" (レベル {item.level})" if item.level is not None else "")
        middle = f" - {item.guild_name}" if item.guild_name else ""
        display_label = f"{first}{middle} - {uid}"
        result.append(
            PlayerInfo(
                uid=uid,
                name=name,
                display_label=display_label,
                source="+".join(sources),
                sources=sources,
                missing_player_save=item.player_save_path is None,
                player_save_path=item.player_save_path,
                level=item.level,
                guild_id=item.guild_id,
                guild_name=item.guild_name,
                last_online_real_time=item.last_online_real_time,
                role=item.role,
                is_guild_admin=item.is_guild_admin,
                system_candidate=uid == _SYSTEM_PLAYER_UID,
                warnings=tuple(item.warnings),
            )
        )
    result.sort(
        key=lambda item: (
            item.system_candidate,
            item.name.casefold(),
            item.uid,
        )
    )
    return result


def find_player_save_path(save_folder: str | Path, uid: Any) -> Path | None:
    """Return the exact strict primary player file for ``uid``, if present."""

    folder = _coerce_save_folder(save_folder)
    target = normalize_uid(uid)
    return _strict_player_save_files(folder).get(target)


__all__ = [
    "DiscoveryError",
    "PlayerInfo",
    "PlayerSaveIdentity",
    "WorldInfo",
    "discover_players",
    "discover_worlds",
    "enrich_players_from_backup",
    "extract_player_save_identity",
    "find_palserver_root",
    "find_player_save_path",
]
