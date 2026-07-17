from __future__ import annotations

from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


discovery = import_from("uid_pal_editor.discovery")
identifiers = import_from("uid_pal_editor.identifiers")

UID_ROSTER = "01234567000000000000000000000000"
UID_ORPHAN = "AF066608000000000000000000000000"
UID_FILE_ONLY = "B98F6E54000000000000000000000000"
UID_INDEPENDENT = "F68A3AC4000000000000000000000000"
UID_NOT_PLAYER = "285D0B40000000000000000000000000"
UID_SYSTEM = "00000000000000000000000000000001"
GUILD_ID = "11111111111111111111111111111111"
INDEPENDENT_GUILD_ID = "22222222222222222222222222222222"


def prop(value, property_type="StructProperty"):
    return {"id": None, "type": property_type, "value": value}


def byte_prop(value):
    return prop({"type": "None", "value": value}, "ByteProperty")


def player_character(uid, name, level, *, is_player=True):
    parameter = {
        "IsPlayer": prop(is_player, "BoolProperty"),
        "NickName": prop(name, "StrProperty"),
        "Level": byte_prop(level),
    }
    return {
        "key": {"PlayerUId": prop(uid)},
        "value": {
            "RawData": {
                "type": "ArrayProperty",
                "value": {
                    "object": {"SaveParameter": prop(parameter)},
                },
            }
        },
    }


def level_fixture():
    guild = {
        "key": GUILD_ID,
        "value": {
            "GroupType": prop(
                {"type": "EPalGroupType", "value": "EPalGroupType::Guild"},
                "EnumProperty",
            ),
            "RawData": {
                "value": {
                    "group_type": "EPalGroupType::Guild",
                    "group_id": GUILD_ID,
                    "guild_name": "Test Guild",
                    "admin_player_uid": UID_ROSTER,
                    "players": [
                        {
                            "player_uid": UID_ROSTER.lower(),
                            "player_info": {
                                "player_name": "Roster Name",
                                "last_online_real_time": 638_000_000_000_000_000,
                            },
                            "role": 2,
                        }
                    ],
                }
            },
        },
    }
    independent = {
        "key": INDEPENDENT_GUILD_ID,
        "value": {
            "GroupType": prop(
                {
                    "type": "EPalGroupType",
                    "value": "EPalGroupType::IndependentGuild",
                },
                "EnumProperty",
            ),
            "RawData": {
                "value": {
                    "group_type": "EPalGroupType::IndependentGuild",
                    "group_id": INDEPENDENT_GUILD_ID,
                    "guild_name_2": "Solo Group",
                    "player_uid": UID_INDEPENDENT,
                    "player_info": {
                        "player_name": "Solo Player",
                        "last_online_real_time": 637_000_000_000_000_000,
                    },
                }
            },
        },
    }
    return {
        "properties": {
            "worldSaveData": {
                "value": {
                    "GroupSaveDataMap": {"value": [guild, independent]},
                    "CharacterSaveParameterMap": {
                        "value": [
                            player_character(UID_ROSTER, "Character Nick", 80),
                            player_character(UID_ORPHAN, "Orphan Player", 42),
                            player_character(
                                UID_NOT_PLAYER, "Not A Player", 20, is_player=False
                            ),
                        ]
                    },
                }
            }
        }
    }


def player_save_fixture(
    uid=UID_ROSTER,
    *,
    platform: str | None = None,
    extra: dict | None = None,
):
    save_data = {"PlayerUId": prop(uid)}
    if platform is not None:
        save_data["PlayerPlatform"] = prop(
            {"type": "EPalPlayerPlatform", "value": platform},
            "EnumProperty",
        )
    if extra:
        save_data.update(extra)
    return {"properties": {"SaveData": prop(save_data)}}


def player_info(uid: str, **overrides):
    values = {
        "uid": uid,
        "name": f"Player {uid[:8]}",
        "display_label": uid,
        "source": "player_file",
        "sources": ("player_file",),
        "missing_player_save": False,
    }
    values.update(overrides)
    return discovery.PlayerInfo(**values)


def make_world(root: Path, profile: str, world_id: str) -> Path:
    folder = root / "Pal" / "Saved" / "SaveGames" / profile / world_id
    folder.mkdir(parents=True)
    (folder / "Level.sav").write_bytes(b"level")
    (folder / "LevelMeta.sav").write_bytes(b"meta")
    return folder


def test_find_palserver_root_from_root_and_nested_path(tmp_path):
    server = tmp_path / "PalServer"
    world = make_world(server, "0", "WORLD_A")

    assert discovery.find_palserver_root(server) == server.resolve()
    assert discovery.find_palserver_root(world / "Level.sav") == server.resolve()
    assert discovery.find_palserver_root(tmp_path / "missing") is None


def test_discover_worlds_is_fixed_depth_and_ignores_backup_trees(
    tmp_path,
):
    server = tmp_path / "PalServer"
    world_a = make_world(server, "0", "WORLD_A")
    world_b = make_world(server, "0", "WORLD_B")

    server_backup = (
        server
        / "Pal"
        / "Saved"
        / "SaveGames"
        / "0"
        / "backup"
        / "world"
        / "2026.01.01-00.00.00"
    )
    server_backup.mkdir(parents=True)
    (server_backup / "Level.sav").write_bytes(b"backup")
    tool_backup = world_a / "tool_backups" / "2026-01-01_00-00-00"
    tool_backup.mkdir(parents=True)
    (tool_backup / "Level.sav").write_bytes(b"tool backup")
    fake_profile = (
        server / "Pal" / "Saved" / "SaveGames" / "backup" / "WORLD_COPY"
    )
    fake_profile.mkdir(parents=True)
    (fake_profile / "Level.sav").write_bytes(b"copy")

    worlds = discovery.discover_worlds(server)

    assert [item.world_id for item in worlds] == ["WORLD_A", "WORLD_B"]
    assert [item.display_label for item in worlds] == ["WORLD_A", "WORLD_B"]
    assert all(item.profile_id == "0" for item in worlds)
    assert {item.level_path for item in worlds} == {
        (world_a / "Level.sav").resolve(),
        (world_b / "Level.sav").resolve(),
    }


@pytest.mark.parametrize("selector", ["server", "savegames", "profile", "world", "level"])
def test_discover_worlds_accepts_supported_path_scopes(tmp_path, selector):
    server = tmp_path / "PalServer"
    world = make_world(server, "0", "WORLD_A")
    choices = {
        "server": server,
        "savegames": server / "Pal" / "Saved" / "SaveGames",
        "profile": server / "Pal" / "Saved" / "SaveGames" / "0",
        "world": world,
        "level": world / "Level.sav",
    }

    result = discovery.discover_worlds(choices[selector])

    assert len(result) == 1
    assert result[0].world_id == "WORLD_A"
    assert result[0].save_folder == world.resolve()
    assert result[0].display_label == "WORLD_A"


def test_initial_world_discovery_never_reads_level_meta(tmp_path, monkeypatch):
    server = tmp_path / "PalServer"
    world = make_world(server, "0", "WORLD_A")

    # Importing/using the save codec would violate the backup-before-open
    # boundary.  Poison the module name so accidental decoding is observable.
    import sys

    monkeypatch.setitem(sys.modules, "uid_pal_editor.codec", None)

    result = discovery.discover_worlds(world)[0]

    assert result.world_name == "WORLD_A"
    assert result.display_label == "WORLD_A"
    assert result.warnings == (
        "安全なワールド検索ではLevelMeta.savのメタデータを読み込みませんでした",
    )


def test_file_only_player_discovery_accepts_only_strict_primary_files(tmp_path):
    world = tmp_path / "WORLD"
    players = world / "Players"
    players.mkdir(parents=True)
    (world / "Level.sav").write_bytes(b"level")
    (players / f"{UID_FILE_ONLY.lower()}.sav").write_bytes(b"player")
    (players / f"{UID_SYSTEM}.sav").write_bytes(b"system")
    (players / f"{UID_FILE_ONLY}_dps.sav").write_bytes(b"dps")
    (players / "not-a-uid.sav").write_bytes(b"invalid")
    (players / f"{'0' * 32}.sav").write_bytes(b"zero")
    nested = players / "nested"
    nested.mkdir()
    (nested / f"{UID_ORPHAN}.sav").write_bytes(b"nested")

    result = discovery.discover_players(None, world)

    assert [item.uid for item in result] == [UID_FILE_ONLY, UID_SYSTEM]
    assert result[0].name == f"不明なユーザー ({UID_FILE_ONLY[:8]})"
    assert result[0].source == "player_file"
    assert result[0].sources == ("player_file",)
    assert result[0].missing_player_save is False
    assert result[0].system_candidate is False
    assert result[1].system_candidate is True


def test_player_union_and_character_name_precedence(tmp_path):
    world = tmp_path / "WORLD"
    players = world / "Players"
    players.mkdir(parents=True)
    (world / "Level.sav").write_bytes(b"level")
    (players / f"{UID_ROSTER}.sav").write_bytes(b"player")
    (players / f"{UID_FILE_ONLY}.sav").write_bytes(b"file only")

    result = discovery.discover_players(level_fixture(), world)
    by_uid = {item.uid: item for item in result}

    assert set(by_uid) == {
        UID_ROSTER,
        UID_ORPHAN,
        UID_FILE_ONLY,
        UID_INDEPENDENT,
    }
    roster = by_uid[UID_ROSTER]
    assert roster.name == "Character Nick"
    assert roster.level == 80
    assert roster.guild_id == GUILD_ID
    assert roster.guild_name == "Test Guild"
    assert roster.role == 2
    assert roster.is_guild_admin is True
    assert roster.sources == ("guild", "character", "player_file")
    assert roster.source == "guild+character+player_file"
    assert roster.missing_player_save is False
    assert "Character Nick (レベル 80)" in roster.display_label
    assert UID_ROSTER in roster.display_label
    assert any("プレイヤー名が競合" in warning for warning in roster.warnings)

    orphan = by_uid[UID_ORPHAN]
    assert orphan.name == "Orphan Player"
    assert orphan.sources == ("character",)
    assert orphan.missing_player_save is True

    file_only = by_uid[UID_FILE_ONLY]
    assert file_only.sources == ("player_file",)
    assert file_only.missing_player_save is False

    independent = by_uid[UID_INDEPENDENT]
    assert independent.name == "Solo Player"
    assert independent.guild_name == "Solo Group"
    assert independent.sources == ("independent_guild",)
    assert independent.missing_player_save is True

    assert UID_NOT_PLAYER not in by_uid


def test_find_player_save_path_uses_canonical_uid_and_exact_file(tmp_path):
    world = tmp_path / "WORLD"
    players = world / "Players"
    players.mkdir(parents=True)
    (world / "Level.sav").write_bytes(b"level")
    expected = players / f"{UID_ROSTER.lower()}.sav"
    expected.write_bytes(b"player")

    assert (
        discovery.find_player_save_path(world, f"UID{UID_ROSTER}")
        == expected.resolve()
    )
    assert discovery.find_player_save_path(world, UID_ORPHAN) is None
    with pytest.raises(identifiers.UIDValidationError):
        discovery.find_player_save_path(world, "not-a-uid")


def test_discovery_rejects_missing_or_non_level_file(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(discovery.DiscoveryError, match="存在しません"):
        discovery.discover_worlds(missing)

    other = tmp_path / "other.sav"
    other.write_bytes(b"not level")
    with pytest.raises(discovery.DiscoveryError, match="Level.savを指定"):
        discovery.discover_worlds(other)


def test_extract_player_save_identity_reads_allowlisted_direct_fields_only():
    ticks = 638_000_000_000_000_000
    decoded = player_save_fixture(
        platform="EPalPlayerPlatform::Steam",
        extra={
            "SteamID64": prop("76561198000000000", "UInt64Property"),
            "PlatformAccountId": prop("account-alpha", "StrProperty"),
            "LastOnlineDateTime": prop(ticks),
            "RecordData": prop(
                {
                    "SteamID64": prop(
                        "76561198999999999", "UInt64Property"
                    ),
                    "PsnAccountId": prop(123, "UInt64Property"),
                }
            ),
        },
    )

    identity = discovery.extract_player_save_identity(decoded, f"UID{UID_ROSTER}")

    assert identity.expected_uid == UID_ROSTER
    assert identity.save_uid == UID_ROSTER
    assert identity.uid_matches is True
    assert identity.platform == "Steam"
    assert identity.platform_raw == "EPalPlayerPlatform::Steam"
    assert identity.steam_id64 == "76561198000000000"
    assert identity.account_id == "account-alpha"
    assert identity.account_id_type == "PlatformAccountId"
    assert identity.last_online_time == ticks
    assert identity.last_online_iso is not None
    assert identity.warnings == ()


def test_extract_player_save_identity_reads_psn_uint64_account_id():
    decoded = player_save_fixture(
        platform="EPalPlayerPlatform::PS5",
        extra={
            "PsnAccountId": prop(
                3_494_465_378_151_584_608, "UInt64Property"
            )
        },
    )

    identity = discovery.extract_player_save_identity(decoded, UID_ROSTER)

    assert identity.platform == "PlayStation 5"
    assert identity.account_id == "3494465378151584608"
    assert identity.account_id_type == "PsnAccountId"
    assert identity.steam_id64 is None


def test_extract_player_save_identity_never_infers_steam_id_from_pal_uid():
    identity = discovery.extract_player_save_identity(
        player_save_fixture(platform="EPalPlayerPlatform::Steam"),
        UID_ROSTER,
    )

    assert identity.uid_matches is True
    assert identity.platform == "Steam"
    assert identity.steam_id64 is None
    assert identity.account_id is None


def test_extract_player_save_identity_warns_for_mismatch_and_missing_uid():
    mismatch = discovery.extract_player_save_identity(
        player_save_fixture(uid=UID_ORPHAN), UID_ROSTER
    )
    missing = discovery.extract_player_save_identity(
        {"properties": {"SaveData": prop({})}}, UID_ROSTER
    )

    assert mismatch.save_uid == UID_ORPHAN
    assert mismatch.uid_matches is False
    assert any("一致しません" in warning for warning in mismatch.warnings)
    assert missing.save_uid is None
    assert missing.uid_matches is False
    assert any("PlayerUId が見つかりません" in warning for warning in missing.warnings)


def test_extract_player_save_identity_rejects_malformed_metadata():
    decoded = player_save_fixture(
        extra={
            "PlayerPlatform": prop(123, "IntProperty"),
            "SteamId": prop(True, "BoolProperty"),
            "PsnAccountId": prop(-1, "Int64Property"),
            "LastOnlineDateTime": prop("not-ticks", "StrProperty"),
        }
    )

    identity = discovery.extract_player_save_identity(decoded, UID_ROSTER)

    assert identity.platform is None
    assert identity.steam_id64 is None
    assert identity.account_id is None
    assert identity.last_online_time is None
    assert any("PlayerPlatform" in warning for warning in identity.warnings)
    assert any("SteamId" in warning for warning in identity.warnings)
    assert any("PsnAccountId" in warning for warning in identity.warnings)
    assert any("LastOnlineDateTime" in warning for warning in identity.warnings)


def test_enrich_players_from_backup_merges_only_matching_primary_files(tmp_path):
    backup = tmp_path / "backup-world"
    backup_players = backup / "Players"
    backup_players.mkdir(parents=True)
    (backup / "Level.sav").write_bytes(b"backup level")
    (backup_players / f"{UID_ROSTER}.sav").write_bytes(b"roster")
    (backup_players / f"{UID_ORPHAN}.sav").write_bytes(b"mismatch")
    # A DPS sidecar is not a primary Player.sav and must not satisfy a row.
    (backup_players / f"{UID_FILE_ONLY}_dps.sav").write_bytes(b"dps")

    live_player_path = tmp_path / "live" / "Players" / f"{UID_ROSTER}.sav"
    rows = [
        player_info(UID_ROSTER, player_save_path=live_player_path),
        player_info(UID_ORPHAN),
        player_info(UID_FILE_ONLY),
    ]
    decoded_paths: list[Path] = []

    def decode(path: Path):
        decoded_paths.append(path)
        assert path.parent == backup_players.resolve()
        if path.stem == UID_ROSTER:
            return player_save_fixture(
                platform="EPalPlayerPlatform::Steam",
                extra={
                    "SteamId64": prop(
                        76_561_198_000_000_000, "UInt64Property"
                    )
                },
            )
        return player_save_fixture(
            uid=UID_NOT_PLAYER,
            platform="EPalPlayerPlatform::PS5",
            extra={"PsnAccountId": prop(1234, "UInt64Property")},
        )

    result = discovery.enrich_players_from_backup(rows, backup, decode)
    by_uid = {item.uid: item for item in result}

    roster = by_uid[UID_ROSTER]
    assert roster.player_save_uid_matches is True
    assert roster.platform == "Steam"
    assert roster.steam_id64 == "76561198000000000"
    assert roster.player_save_path == live_player_path

    mismatch = by_uid[UID_ORPHAN]
    assert mismatch.player_save_uid == UID_NOT_PLAYER
    assert mismatch.player_save_uid_matches is False
    assert mismatch.platform is None
    assert mismatch.account_id is None
    assert any("一致しません" in warning for warning in mismatch.identity_warnings)

    missing = by_uid[UID_FILE_ONLY]
    assert missing.player_save_uid_matches is None
    assert any("対応するPlayer.sav" in warning for warning in missing.identity_warnings)
    assert {path.name for path in decoded_paths} == {
        f"{UID_ROSTER}.sav",
        f"{UID_ORPHAN}.sav",
    }
