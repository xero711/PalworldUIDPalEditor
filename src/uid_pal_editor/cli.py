from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any, Iterable

from .catalog import (
    WORK_SUITABILITY_ORDER,
    audit_game_data_catalog,
    load_game_data_catalog,
)
from .codec import decode_save, sha256_bytes
from .config import DEFAULT_TARGET_UID, TOOL_NAME, TOOL_VERSION, load_config
from .discovery import discover_players, discover_worlds
from .identifiers import normalize_uid
from .maximization import maximize_export_payload
from .passive_optimization import (
    SUPPORTED_PROFILES,
    optimize_passives_export_payload,
)
from .safety import create_backup, resolve_level_path
from .session import SaveSession


logger = logging.getLogger(__name__)

_LOCATION_LABELS = {
    "Party": "手持ち",
    "PalBox": "パルボックス",
    "BaseWorker": "拠点配置",
    "Other": "その他",
    "Unslotted": "未配置",
}


class JapaneseArgumentParser(argparse.ArgumentParser):
    """argparseの固定UI文言を日本語で表示するパーサー。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = "位置引数"
        self._optionals.title = "オプション"
        self.add_argument(
            "-h",
            "--help",
            action="help",
            help="このヘルプを表示して終了",
        )

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "使用法:", 1)

    def format_help(self) -> str:
        return super().format_help().replace("usage:", "使用法:", 1)

    @staticmethod
    def _japanese_error(message: str) -> str:
        required = "the following arguments are required: "
        if message.startswith(required):
            return "次の引数は必須です: " + message[len(required) :]
        if message.startswith("unrecognized arguments: "):
            return "認識できない引数です: " + message.removeprefix(
                "unrecognized arguments: "
            )
        patterns = (
            (
                r"^argument (.+): expected one argument$",
                r"引数 \1 には値が1つ必要です",
            ),
            (
                r"^argument (.+): expected at least one argument$",
                r"引数 \1 には1つ以上の値が必要です",
            ),
            (
                r"^argument (.+): invalid choice: (.+) \(choose from (.+)\)$",
                r"引数 \1 の選択値 \2 は無効です（選択可能: \3）",
            ),
            (
                r"^argument (.+): not allowed with argument (.+)$",
                r"引数 \1 は \2 と同時に指定できません",
            ),
            (
                r"^one of the arguments (.+) is required$",
                r"次のいずれかの引数が必要です: \1",
            ),
            (
                r"^ambiguous option: (.+) could match (.+)$",
                r"省略形 \1 は複数の候補 \2 に一致するため特定できません",
            ),
        )
        for pattern, replacement in patterns:
            if re.match(pattern, message):
                return re.sub(pattern, replacement, message)
        return message

    def error(self, message: str) -> None:
        """argparseの利用者向けエラー見出しと必須引数文を日本語化する。"""

        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: エラー: {self._japanese_error(message)}\n")


def configure_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _save_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--save",
        required=True,
        type=Path,
        help="セーブフォルダーまたはLevel.savのパス",
    )


def _uid_argument(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    parser.add_argument(
        "--uid",
        required=required,
        default=None if required else DEFAULT_TARGET_UID,
        help=f"対象プレイヤーUID（既定値: {DEFAULT_TARGET_UID}）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = JapaneseArgumentParser(
        prog="python main.py",
        description=f"{TOOL_NAME} {TOOL_VERSION} - Palworld 1.0 専用サーバーセーブ対応",
    )
    parser.add_argument("--verbose", action="store_true", help="デバッグログを表示")
    parser.add_argument("--config", type=Path, help="値検証設定JSON")
    sub = parser.add_subparsers(dest="command")

    list_worlds = sub.add_parser(
        "list-worlds",
        help="PalServerまたはSaveGamesフォルダー内の有効なワールドを一覧表示",
    )
    list_worlds.add_argument("--server-root", required=True, type=Path)

    list_users = sub.add_parser(
        "list-users",
        help="バックアップ後、選択したワールドのユーザーを一覧表示",
    )
    _save_argument(list_users)

    scan = sub.add_parser("scan", help="Level.savを展開してラウンドトリップ検証")
    _save_argument(scan)
    _uid_argument(scan, required=False)

    find_player = sub.add_parser(
        "find-player", help="指定UIDと完全一致する箇所を再帰検索"
    )
    _save_argument(find_player)
    _uid_argument(find_player)
    find_player.add_argument("--max-results", type=int)

    list_pals = sub.add_parser("list-pals", help="対象ユーザー所有パルを一覧表示")
    _save_argument(list_pals)
    _uid_argument(list_pals)
    list_pals.add_argument(
        "--editable-only", action="store_true", help="推定された読取専用の拠点パルを非表示"
    )

    export = sub.add_parser("export-pals", help="対象パルのデータをJSONへ出力")
    _save_argument(export)
    _uid_argument(export)
    export.add_argument("--out", required=True, type=Path)
    export.add_argument(
        "--fast-read-only",
        action="store_true",
        help=(
            "GUI表示専用の高速読込。重複カタログ情報と開始時バックアップを省略し、"
            "保存用の完全検証は後続のimport dry-runで実行"
        ),
    )

    import_cmd = sub.add_parser(
        "import-pals", help="パルJSONを検証・差分表示し、必要に応じて反映"
    )
    _save_argument(import_cmd)
    _uid_argument(import_cmd)
    import_cmd.add_argument("--in", required=True, type=Path, dest="input_path")
    import_cmd.add_argument(
        "--dry-run", action="store_true", help="Level.savへ書き込まない"
    )
    import_cmd.add_argument(
        "--skip-opening-backup",
        action="store_true",
        help="dry-run時のみ、開始時バックアップの作成を省略",
    )
    import_cmd.add_argument(
        "--yes", action="store_true", help="差分表示後、確認入力なしで適用"
    )
    import_cmd.add_argument(
        "--force-server-running",
        action="store_true",
        help="上級者向け／危険: PalServer検出中の保存を許可",
    )
    import_cmd.add_argument(
        "--expected-source-sha256",
        help="dry-runで確認したLevel.savのSHA-256（変更時は適用を拒否）",
    )
    import_cmd.add_argument(
        "--expected-input-sha256",
        help="dry-runで確認したインポートJSONのSHA-256（変更時は適用を拒否）",
    )
    import_cmd.add_argument(
        "--expected-player-sha256",
        help="事前検証時の対象Players/<UID>.sav SHA-256（未存在時はMISSING）",
    )
    import_cmd.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="GUI連携用の処理結果を単一JSONで出力",
    )

    backup = sub.add_parser("create-backup", help="検証付きtool_backupsスナップショットを作成")
    _save_argument(backup)
    backup.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="GUI連携用の処理結果を単一JSONで出力",
    )

    catalog_status = sub.add_parser(
        "catalog-status",
        help="同梱の最新ゲームIDカタログとSteamサーバービルドを検証",
    )
    catalog_status.add_argument("--game-data", type=Path)
    catalog_status.add_argument(
        "--server-root",
        type=Path,
        help="appmanifest_2394010.acf検索に使うSteamインストール配下のパス（任意）",
    )

    new_elements = sub.add_parser(
        "scan-new-elements",
        help="対象UIDで見つかったPalworld 1.0の項目とIDを表示",
    )
    _save_argument(new_elements)
    _uid_argument(new_elements)
    new_elements.add_argument("--max-results", type=int, default=1000)

    ui_catalog = sub.add_parser(
        "ui-catalog",
        help="XAML GUI用のID一覧・表示名・ゲーム上限をJSONで出力",
    )
    ui_catalog.add_argument("--game-data", type=Path)
    ui_catalog.add_argument(
        "--compact",
        action="store_true",
        help="GUIプロトコル用に空白を省いた単一行JSONを出力",
    )

    maximize_json = sub.add_parser(
        "maximize-json",
        help="エクスポートJSON内の指定パルを安全上限まで最強化",
    )
    maximize_json.add_argument("--in", required=True, type=Path, dest="input_path")
    maximize_json.add_argument("--out", required=True, type=Path)
    maximize_json.add_argument("--instance-id", required=True)

    optimize_passives_json = sub.add_parser(
        "optimize-passives-json",
        help="エクスポートJSON内の指定パルへ監査済みパッシブ構成を適用",
    )
    optimize_passives_json.add_argument(
        "--in", required=True, type=Path, dest="input_path"
    )
    optimize_passives_json.add_argument("--out", required=True, type=Path)
    optimize_passives_json.add_argument("--instance-id", required=True)
    optimize_passives_json.add_argument(
        "--profile",
        required=True,
        choices=SUPPORTED_PROFILES,
    )

    duplicate = sub.add_parser(
        "duplicate-pal",
        help="指定UIDが所有する編集可能なパルをパルボックスへ複製",
    )
    _save_argument(duplicate)
    _uid_argument(duplicate)
    duplicate.add_argument("--instance-id", required=True)
    duplicate.add_argument(
        "--count",
        type=int,
        default=1,
        help="複製する体数（既定: 1、設定ファイルの上限まで）",
    )
    duplicate.add_argument(
        "--new-instance-id",
        action="append",
        help="事前検証で生成した複製先InstanceId（体数分繰り返して指定）",
    )
    duplicate.add_argument("--dry-run", action="store_true")
    duplicate.add_argument("--yes", action="store_true")
    duplicate.add_argument("--force-server-running", action="store_true")
    duplicate.add_argument(
        "--expected-source-sha256",
        help="dry-runで確認したLevel.savのSHA-256（変更時は複製を拒否）",
    )
    duplicate.add_argument(
        "--expected-player-sha256",
        help="事前検証時の対象Players/<UID>.sav SHA-256",
    )
    duplicate.add_argument(
        "--expected-plan-sha256",
        help="dry-runが返した複製ID・コンテナ・スロット計画のSHA-256",
    )
    duplicate.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="GUI連携用の処理結果を単一JSONで出力",
    )

    delete = sub.add_parser(
        "delete-pals",
        help="指定UIDが所有する編集可能なパルをInstanceId単位で一括削除",
    )
    _save_argument(delete)
    _uid_argument(delete)
    delete.add_argument(
        "--instance-id",
        action="append",
        required=True,
        help="削除対象InstanceId（削除する体数分繰り返して指定）",
    )
    delete.add_argument("--dry-run", action="store_true")
    delete.add_argument("--yes", action="store_true")
    delete.add_argument("--force-server-running", action="store_true")
    delete.add_argument(
        "--expected-source-sha256",
        help="dry-runで確認したLevel.savのSHA-256（変更時は削除を拒否）",
    )
    delete.add_argument(
        "--expected-player-sha256",
        help="事前検証時の対象Players/<UID>.sav SHA-256",
    )
    delete.add_argument(
        "--expected-plan-sha256",
        help="dry-runが返した削除対象・参照位置計画のSHA-256",
    )
    delete.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="GUI連携用の処理結果を単一JSONで出力",
    )

    gui = sub.add_parser("gui", help="Windows GUIを起動")
    gui.add_argument("--save", type=Path)
    gui.add_argument("--uid", default=DEFAULT_TARGET_UID)
    gui.add_argument(
        "--smoke-test",
        action="store_true",
        help="画面を表示せずGUI／ワールド選択を初期化して終了",
    )
    return parser


def _open(
    args: argparse.Namespace,
    *,
    backup_before_open: bool = True,
    fast_read_only: bool = False,
) -> SaveSession:
    config = load_config(args.config)
    return SaveSession.open(
        args.save,
        args.uid,
        config=config,
        backup_before_open=backup_before_open,
        fast_read_only=fast_read_only,
    )


def _print_scan(session: SaveSession) -> None:
    document = session.level
    print(f"ツールバージョン     : {TOOL_VERSION}")
    print(f"ファイル             : {document.path}")
    print(f"セーブ形式           : {document.save_format}（type={document.save_type}）")
    print(f"圧縮状態のサイズ     : {document.compressed_size:,} バイト")
    print(f"展開後のサイズ       : {document.decompressed_size:,} バイト")
    print("GVAS読み込み         : 成功")
    print("Int64Property        : 読み書き対応（符号付きリトルエンディアン）")
    print("UInt64Property       : 読み書き対応（符号なしリトルエンディアン）")
    print("ルートキー           : " + ", ".join(document.gvas.properties))
    print("worldSaveDataのキー  :")
    for key in session.world:
        value = session.world[key]
        payload = value.get("value") if isinstance(value, dict) else None
        if isinstance(payload, list):
            suffix = f" ({len(payload):,})"
        elif isinstance(payload, dict) and isinstance(payload.get("values"), list):
            suffix = f" ({len(payload['values']):,})"
        else:
            suffix = ""
        print(f"  - {key}{suffix}")
    if document.opaque_paths:
        print(f"不透明／未知プロパティ: {len(document.opaque_paths)}")
        for path, type_name in document.opaque_paths:
            print(f"  - {type_name}: {path}")
    else:
        print("不透明／未知プロパティ: 0")
    report = session.round_trip_report()
    print(f"GVASラウンドトリップ : {'バイト一致' if report.gvas_identical else '不一致'}")
    print(f"GVAS SHA-256 入力    : {report.source_gvas_sha256}")
    print(f"GVAS SHA-256 出力    : {report.written_gvas_sha256}")
    print(f"保存候補の再解析     : {'成功' if report.reparsed else '失敗'}")
    audit = session.catalog_audit
    print(f"ゲームデータカタログ : {session.catalog.catalog_id or 'バージョン情報なし'}")
    print(f"カタログ件数         : {json.dumps(session.catalog.counts, sort_keys=True)}")
    if audit is not None:
        print(
            "カタログ／ビルド検証 : "
            + ("正常" if audit.ok else "失敗: " + "; ".join(audit.errors))
        )
        print(
            "サーバービルド       : "
            f"{audit.detected_server_build_id or '不明'} "
            f"（カタログ想定 {audit.expected_server_build_id or '不明'}）"
        )
    unknown = session.unknown_catalog_ids()
    print(
        "最新カタログにないID : "
        + ", ".join(f"{key}={len(value)}" for key, value in unknown.items())
    )
    print(f"開始時バックアップ   : {session.opening_backup}")


def _clip(value: Any, length: int) -> str:
    text = str(value if value is not None else "")
    return text if len(text) <= length else text[: max(0, length - 1)] + "…"


def _print_pals(records: Iterable[Any]) -> None:
    rows = list(records)
    header = (
        f"{'#':>4}  {'所在':<10} {'Lv':>3} {'キャラクターID':<27} "
        f"{'ニックネーム':<16} {'HP/攻撃/防御 IV':<13} {'パッシブスキル':<36} {'モード':<8}"
    )
    print(header)
    print("-" * len(header))
    for index, record in enumerate(rows, 1):
        ivs = f"{record.hp_iv}/{record.attack_iv}/{record.defense_iv}"
        passives = ",".join(record.passive_skills)
        mode = "読取専用" if record.readonly else "編集可能"
        print(
            f"{index:>4}  {_clip(_LOCATION_LABELS.get(record.location, record.location), 10):<10} "
            f"{str(record.level or ''):>3} {_clip(record.character_id, 27):<27} "
            f"{_clip(record.nickname, 16):<16} {_clip(ivs, 13):<13} "
            f"{_clip(passives, 36):<36} {_clip(mode, 8):<8}"
        )
    print(f"合計: {len(rows)}体")


def _write_json(
    path: Path,
    payload: dict[str, Any],
    *,
    pretty: bool = True,
) -> Path:
    destination = path.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        rendered = (
            json.dumps(payload, ensure_ascii=False, indent=2)
            if pretty
            else json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        temporary.write_text(rendered + "\n", encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def _print_diff(changes: list[dict[str, Any]]) -> None:
    if not changes:
        print("変更はありません。")
        return
    print(f"検証済みの変更（{len(changes)}項目）:")
    for item in changes:
        before = json.dumps(item["before"], ensure_ascii=False, default=str)
        after = json.dumps(item["after"], ensure_ascii=False, default=str)
        print(
            f"  {item['pal_instance_id']} [{item.get('character_id', '')}] "
            f"{item['field']}: {before} -> {after}"
        )


def _print_import_result(result: Any) -> None:
    warnings = getattr(result, "warnings", None)
    processed = getattr(result, "processed_count", None)
    matched = getattr(result, "matched_count", None)
    applied = getattr(result, "applied_count", None)
    changed = getattr(result, "changed_count", None)
    skipped = getattr(result, "skipped_count", None)
    if processed is not None:
        print(
            "インポート結果: "
            f"処理={processed}, 一致={matched}, 適用={applied}, "
            f"変更={changed}, スキップ={skipped}"
        )
    if warnings:
        for warning in warnings:
            print(f"警告: {warning}")


def _operation_result_payload(
    command: str,
    *,
    status: str,
    applied: bool,
    session: SaveSession,
    changes: list[dict[str, Any]],
    result: Any | None = None,
    saved_path: Path | None = None,
    input_sha256: str | None = None,
) -> dict[str, Any]:
    """Return the stable machine-readable contract used by the WPF frontend."""

    payload: dict[str, Any] = {
        "protocol_version": 1,
        "command": command,
        "status": status,
        "applied": applied,
        "saved_path": str(saved_path) if saved_path is not None else None,
        "backup_path": (
            str(session.last_save_backup)
            if session.last_save_backup is not None
            else None
        ),
        "opening_backup_path": (
            str(session.opening_backup) if session.opening_backup is not None else None
        ),
        "source_sha256": session.level.source_sha256,
        "player_sha256": session.player_source_sha256,
        "input_sha256": input_sha256,
        "changes": changes,
        "warnings": list(getattr(result, "warnings", ()) or ()),
    }
    if result is not None:
        payload["result"] = {
            "processed": getattr(result, "processed_count", None),
            "matched": getattr(result, "matched_count", None),
            "applied": getattr(result, "applied_count", None),
            "changed": getattr(result, "changed_count", None),
            "skipped": getattr(result, "skipped_count", None),
        }
    return payload


def _verify_expected_source(session: SaveSession, expected_sha256: str | None) -> None:
    if expected_sha256 is None:
        return
    if not re.fullmatch(r"[0-9A-Fa-f]{64}", expected_sha256):
        raise ValueError("--expected-source-sha256には64桁のSHA-256を指定してください")
    if expected_sha256.casefold() != session.level.source_sha256.casefold():
        from .session import SourceChangedError

        raise SourceChangedError(
            "差分確認後にLevel.savが変更されました。再読み込みしてからやり直してください"
        )


def _verify_expected_player(session: SaveSession, expected_sha256: str | None) -> None:
    if expected_sha256 is None:
        return
    if expected_sha256 != "MISSING" and not re.fullmatch(
        r"[0-9A-Fa-f]{64}", expected_sha256
    ):
        raise ValueError(
            "--expected-player-sha256には64桁のSHA-256またはMISSINGを指定してください"
        )
    if expected_sha256.casefold() != session.player_source_sha256.casefold():
        from .session import SourceChangedError

        raise SourceChangedError(
            "事前検証後に対象プレイヤーセーブが変更されました。再読み込みしてください"
        )


def command_list_worlds(args: argparse.Namespace) -> int:
    worlds = discover_worlds(args.server_root)
    payload = {
        "server_root": str(args.server_root.expanduser().resolve()),
        "world_count": len(worlds),
        "worlds": [
            {
                "world_id": item.world_id,
                "world_name": item.world_name,
                "profile_id": item.profile_id,
                "display_label": item.display_label,
                "save_folder": str(item.save_folder),
                "level_path": str(item.level_path),
                "level_size": item.level_size,
                "player_file_count": item.player_file_count,
                "warnings": list(item.warnings),
            }
            for item in worlds
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if worlds else 1


def command_list_users(args: argparse.Namespace) -> int:
    level_path = resolve_level_path(args.save)
    backup = create_backup(level_path)
    decoded = decode_save(level_path)
    players = discover_players(decoded, level_path.parent)
    payload = {
        "level_path": str(level_path),
        "opening_backup": str(backup),
        "user_count": len(players),
        "users": [
            {
                "uid": item.uid,
                "name": item.name,
                "level": item.level,
                "guild_id": item.guild_id,
                "guild_name": item.guild_name,
                "display_label": item.display_label,
                "sources": list(item.sources),
                "player_save_path": (
                    str(item.player_save_path) if item.player_save_path else None
                ),
                "missing_player_save": item.missing_player_save,
                "is_guild_admin": item.is_guild_admin,
                "last_online_real_time": item.last_online_real_time,
                "warnings": list(item.warnings),
            }
            for item in players
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if players else 1


def command_scan(args: argparse.Namespace) -> int:
    session = _open(args)
    _print_scan(session)
    return 0 if session.level.gvas_roundtrip_is_identical() else 2


def command_find_player(args: argparse.Namespace) -> int:
    session = _open(args)
    paths = session.find_uid_paths(max_results=args.max_results)
    for path in paths:
        print(path)
    print(f"UID関連パス検出数: {len(paths)}")
    logger.info("対象UID関連パスを%s件検出しました", len(paths))
    print(f"開始時バックアップ: {session.opening_backup}")
    return 0 if paths else 1


def command_list_pals(args: argparse.Namespace) -> int:
    session = _open(args)
    records = session.editable_records if args.editable_only else session.records
    _print_pals(records)
    print(f"開始時バックアップ: {session.opening_backup}")
    return 0


def command_export_pals(args: argparse.Namespace) -> int:
    fast_read_only = bool(getattr(args, "fast_read_only", False))
    session = _open(
        args,
        backup_before_open=not fast_read_only,
        fast_read_only=fast_read_only,
    )
    output = _write_json(
        args.out,
        session.export_payload(
            include_catalog_metadata=not fast_read_only,
        ),
        pretty=not fast_read_only,
    )
    print(f"パル{len(session.records)}体をエクスポートしました: {output}")
    if fast_read_only:
        print("高速読取専用モード: 保存前に完全検証を実行します")
    else:
        print(f"開始時バックアップ: {session.opening_backup}")
    return 0


def _should_apply(args: argparse.Namespace, *, quiet: bool = False) -> bool:
    if args.dry_run:
        return False
    if args.yes:
        return True
    if not sys.stdin.isatty():
        if not quiet:
            print("対話入力ではないためdry-runのみ実行します。保存する場合は--yesを指定してください。")
        return False
    answer = input("変更をLevel.savへ適用しますか？ 続行する場合は YES と入力: ").strip()
    return answer == "YES"


def command_import_pals(args: argparse.Namespace) -> int:
    skip_opening_backup = bool(getattr(args, "skip_opening_backup", False))
    if skip_opening_backup and not args.dry_run:
        raise ValueError(
            "--skip-opening-backupは--dry-runと同時に指定してください"
        )
    if args.yes:
        if (
            args.expected_source_sha256 is None
            or args.expected_input_sha256 is None
            or args.expected_player_sha256 is None
        ):
            raise ValueError(
                "--yesによる保存には事前検証で得た"
                "--expected-source-sha256、--expected-input-sha256、"
                "--expected-player-sha256が必要です"
            )
    session = (
        _open(args, backup_before_open=False)
        if skip_opening_backup
        else _open(args)
    )
    _verify_expected_source(session, args.expected_source_sha256)
    _verify_expected_player(session, args.expected_player_sha256)
    input_bytes = args.input_path.read_bytes()
    input_sha256 = sha256_bytes(input_bytes)
    if args.expected_input_sha256 is not None:
        if not re.fullmatch(r"[0-9A-Fa-f]{64}", args.expected_input_sha256):
            raise ValueError("--expected-input-sha256には64桁のSHA-256を指定してください")
        if args.expected_input_sha256.casefold() != input_sha256.casefold():
            raise ValueError(
                "差分確認後にインポートJSONが変更されました。差分をもう一度確認してください"
            )
    payload = json.loads(input_bytes.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("インポートするJSONのルートはオブジェクト形式である必要があります")
    result = session.import_payload(payload)
    changes = session.changes()
    if not args.json_output:
        _print_import_result(result)
        _print_diff(changes)
    if not changes:
        if args.json_output:
            print(
                json.dumps(
                    _operation_result_payload(
                        "import-pals",
                        status="no_changes",
                        applied=False,
                        session=session,
                        changes=changes,
                        result=result,
                        input_sha256=input_sha256,
                    ),
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
        return 0
    if not _should_apply(args, quiet=args.json_output):
        if args.json_output:
            print(
                json.dumps(
                    _operation_result_payload(
                        "import-pals",
                        status="dry_run",
                        applied=False,
                        session=session,
                        changes=changes,
                        result=result,
                        input_sha256=input_sha256,
                    ),
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
        else:
            print("dry-run完了。Level.savは変更していません。")
        return 0
    saved = session.save(force_server_running=args.force_server_running)
    if args.json_output:
        print(
            json.dumps(
                _operation_result_payload(
                    "import-pals",
                    status="saved",
                    applied=True,
                    session=session,
                    changes=changes,
                    result=result,
                    saved_path=saved,
                    input_sha256=input_sha256,
                ),
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
    else:
        print(f"保存しました: {saved}")
    return 0


def command_create_backup(args: argparse.Namespace) -> int:
    backup = create_backup(args.save)
    if args.json_output:
        print(
            json.dumps(
                {
                    "protocol_version": 1,
                    "command": "create-backup",
                    "status": "created",
                    "applied": False,
                    "backup_path": str(backup),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"バックアップ: {backup}")
    return 0
    return 0


def command_catalog_status(args: argparse.Namespace) -> int:
    catalog = load_game_data_catalog(args.game_data)
    audit = audit_game_data_catalog(
        args.game_data,
        search_start=args.server_root,
    )
    payload = {
        "tool_version": TOOL_VERSION,
        "catalog_id": catalog.catalog_id,
        "palworld_version": catalog.palworld_version,
        "official_roster_count": catalog.official_roster_count,
        "selectable_character_count": catalog.selectable_character_count,
        "max_level": catalog.max_level,
        "counts": catalog.counts,
        "world_tree_passives": [
            {"id": value, "name": catalog.passive_name(value)}
            for value in sorted(catalog.world_tree_passive_ids, key=str.casefold)
        ],
        "mutation_passives": [
            {"id": value, "name": catalog.passive_name(value)}
            for value in sorted(catalog.mutation_passive_ids, key=str.casefold)
        ],
        "audit": audit.to_dict(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if audit.ok else 2


def command_scan_new_elements(args: argparse.Namespace) -> int:
    if args.max_results < 1:
        raise ValueError("--max-resultsには1以上を指定してください")
    session = _open(args)
    payload = {
        "catalog": {
            "catalog_id": session.catalog.catalog_id,
            "palworld_version": session.catalog.palworld_version,
            "counts": session.catalog.counts,
        },
        "unknown_ids": session.unknown_catalog_ids(),
        "fields": session.scan_palworld_1_0_fields(max_results=args.max_results),
        "opening_backup": str(session.opening_backup) if session.opening_backup else None,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    unknown_count = sum(len(value) for value in payload["unknown_ids"].values())
    return 0 if unknown_count == 0 else 2


def _catalog_entry(catalog: Any, value: str, kind: str) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if kind == "character":
        name = catalog.character_name(value)
        metadata = catalog.character_data(value) or {}
        icon_reference = metadata.get("icon") if isinstance(metadata, dict) else None
        icon_name = (
            Path(str(icon_reference).replace("\\", "/")).with_suffix(".png").name
            if isinstance(icon_reference, str) and icon_reference.strip()
            else None
        )
    elif kind == "passive":
        name = catalog.passive_name(value)
        metadata = catalog.passive_data(value) or {}
        icon_name = None
        classification = catalog.passive_skill_class(value)
        class_labels = {
            "normal": "通常付与",
            "limited": "限定・継承可能",
            "rare": "ラッキー個体",
            "world_tree": "世界樹個体",
            "mutation": "突然変異個体",
            "internal": "内部処理用",
            "unknown": "分類不明",
        }
        rank = metadata.get("rank") if isinstance(metadata, dict) else None
        detail_parts = [class_labels.get(classification, classification)]
        if isinstance(rank, (int, float)) and not isinstance(rank, bool):
            detail_parts.append(f"ランク {rank:g}")
        extra.update(
            {
                "classification": classification,
                "rank": rank
                if isinstance(rank, (int, float)) and not isinstance(rank, bool)
                else None,
                "detail": " / ".join(detail_parts),
            }
        )
    else:
        name = catalog.active_name(value)
        metadata = catalog.active_data(value) or {}
        icon_name = None
        element = metadata.get("element") if isinstance(metadata, dict) else None
        power = (
            metadata.get("display_power", metadata.get("power"))
            if isinstance(metadata, dict)
            else None
        )
        cooldown = metadata.get("cooldown") if isinstance(metadata, dict) else None
        element_labels = {
            "Normal": "無属性",
            "Fire": "炎",
            "Water": "水",
            "Electricity": "雷",
            "Electric": "雷",
            "Leaf": "草",
            "Grass": "草",
            "Dark": "闇",
            "Dragon": "竜",
            "Earth": "地",
            "Ground": "地",
            "Ice": "氷",
        }
        detail_parts: list[str] = []
        if isinstance(element, str) and element:
            detail_parts.append(element_labels.get(element, element))
        if isinstance(power, (int, float)) and not isinstance(power, bool):
            detail_parts.append(f"威力 {power:g}")
        if isinstance(cooldown, (int, float)) and not isinstance(cooldown, bool):
            detail_parts.append(f"CT {cooldown:g}秒")
        extra.update(
            {
                "element": element if isinstance(element, str) else None,
                "power": power
                if isinstance(power, (int, float)) and not isinstance(power, bool)
                else None,
                "cooldown": cooldown
                if isinstance(cooldown, (int, float))
                and not isinstance(cooldown, bool)
                else None,
                "detail": " / ".join(detail_parts),
            }
        )
    description = None
    if isinstance(metadata, dict):
        localized_description = metadata.get("description_ja_JP")
        fallback_description = metadata.get("description")
        description = (
            localized_description
            if isinstance(localized_description, str) and localized_description
            else fallback_description
        )
    if kind == "passive" and isinstance(description, str) and description:
        existing_detail = str(extra.get("detail", "")).strip()
        extra["detail"] = (
            f"{existing_detail} / {description}" if existing_detail else description
        )
    return {
        "id": value,
        "name": name or value,
        "display_label": f"{name or value}  [{value}]",
        "description": description if isinstance(description, str) else "",
        "icon_name": icon_name,
        **extra,
    }


def command_ui_catalog(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    catalog = load_game_data_catalog(args.game_data)
    level_cap = catalog.max_level or config.max_level
    max_exp = catalog.max_pal_exp
    selectable_character_ids = sorted(
        catalog.selectable_character_ids, key=str.casefold
    )
    selectable_passive_id_set = catalog.selectable_passive_skill_ids
    selectable_passive_ids = sorted(selectable_passive_id_set, key=str.casefold)
    safe_universal_active_ids = catalog.safe_universal_active_skill_ids
    default_active_skill_ids = sorted(safe_universal_active_ids, key=str.casefold)
    character_skill_sets: dict[str, dict[str, Any]] = {}
    # Include every save-compatible Pal form (normal, boss, raid and scenario
    # variants), but exclude human/internal CharacterIDs from the UI bridge.
    for character_id in sorted(catalog.pal_character_ids, key=str.casefold):
        # Universal IDs are normalized into one root list instead of repeated
        # hundreds of times.  A set's presence remains meaningful: the WPF
        # bridge unions these direct rows with the root defaults, while an
        # unknown CharacterID fails closed rather than receiving defaults.
        active_details = catalog.active_skill_details_for_character(
            character_id,
            include_universal=False,
        )
        active_ids = list(active_details)
        character_skill_sets[character_id] = {
            "active_skills": active_ids,
            "mastered_skills": list(active_ids),
            "active_skill_details": dict(active_details),
        }
    payload = {
        "tool_version": TOOL_VERSION,
        "catalog_id": catalog.catalog_id,
        "palworld_version": catalog.palworld_version,
        "expected_server_build_id": catalog.expected_server_build_id,
        "official_roster_count": catalog.official_roster_count,
        "selectable_character_count": catalog.selectable_character_count,
        "counts": catalog.counts,
        "skill_policy": {
            "active": "pak_learnset_plus_manifest_audited_universal",
            "passive": "pak_displayable_assignment_source_classified",
            "unknown_or_internal_values": "preserve_existing_only",
        },
        "default_active_skill_ids": default_active_skill_ids,
        "default_passive_skill_ids": list(selectable_passive_ids),
        "work_suitability_ids": list(WORK_SUITABILITY_ORDER),
        "limits": {
            "level": min(config.max_level, level_cap),
            "exp": min(config.max_exp, max_exp) if isinstance(max_exp, int) else config.max_exp,
            "iv": min(100, config.max_iv),
            "soul": min(20, config.max_soul_rank),
            "condensation": min(5, config.max_condensation_rank),
            "work_suitability": 10,
            "duplicate_count": config.max_duplicate_count,
            "delete_count": config.max_duplicate_count,
            "friendship": config.max_friendship_points,
            "hp_storage": config.max_hp,
        },
        "characters": [
            _catalog_entry(catalog, value, "character")
            for value in sorted(catalog.pal_character_ids, key=str.casefold)
        ],
        "selectable_characters": [
            _catalog_entry(catalog, value, "character")
            for value in selectable_character_ids
        ],
        "passives": [
            {
                **_catalog_entry(catalog, value, "passive"),
                "classification": catalog.passive_skill_class(value),
                "selectable": value in selectable_passive_id_set,
                "world_tree": catalog.is_world_tree_passive(value),
                "mutation": catalog.is_mutation_passive(value),
            }
            for value in selectable_passive_ids
        ],
        "active_skills": [
            {
                **_catalog_entry(catalog, value, "active"),
                "universally_usable": value in safe_universal_active_ids,
            }
            for value in sorted(catalog.active_skill_ids, key=str.casefold)
        ],
        "character_skill_sets": character_skill_sets,
    }
    if bool(getattr(args, "compact", False)):
        print(
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def command_maximize_json(args: argparse.Namespace) -> int:
    payload = json.loads(args.input_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("入力JSONのルートはオブジェクト形式である必要があります")
    config = load_config(args.config)
    catalog = load_game_data_catalog()
    maximized, summary = maximize_export_payload(
        payload,
        args.instance_id,
        config=config,
        catalog=catalog,
    )
    output = _write_json(args.out, maximized)
    print(
        json.dumps(
            {
                "output": str(output),
                "instance_id": summary.instance_id,
                "changed_fields": list(summary.changed_fields),
                "skipped_fields": list(summary.skipped_fields),
                "learned_skill_count": summary.learned_skill_count,
                "work_suitability_count": summary.work_suitability_count,
                "maximized_work_suitability": summary.maximized_work_suitability,
                "derived_stats": dict(summary.derived_stats),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_optimize_passives_json(args: argparse.Namespace) -> int:
    payload = json.loads(args.input_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("入力JSONのルートはオブジェクト形式である必要があります")
    catalog = load_game_data_catalog()
    optimized, summary = optimize_passives_export_payload(
        payload,
        args.instance_id,
        profile=args.profile,
        catalog=catalog,
    )
    output = _write_json(args.out, optimized)
    print(
        json.dumps(
            {
                "output": str(output),
                "summary": {
                    "instance_id": summary.instance_id,
                    "profile": summary.profile,
                    "passive_ids": list(summary.passive_ids),
                    "passive_names": list(summary.passive_names),
                    "detected_elements": list(summary.detected_elements),
                    "effect_totals": dict(summary.effect_totals),
                    "changed_fields": list(summary.changed_fields),
                    "derived_stats": dict(summary.derived_stats),
                    "derived_max_hp": summary.derived_max_hp,
                    "hp_before": summary.hp_before,
                    "hp_after": summary.hp_after,
                    "hp_adjusted": summary.hp_adjusted,
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_duplicate_pal(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if isinstance(args.count, bool) or not isinstance(args.count, int):
        raise ValueError("--countは整数で指定してください")
    if not 1 <= args.count <= config.max_duplicate_count:
        raise ValueError(
            f"--countは1～{config.max_duplicate_count}の範囲で指定してください"
        )
    raw_new_ids = args.new_instance_id
    if raw_new_ids is None:
        planned_ids: list[str] | None = None
    elif isinstance(raw_new_ids, str):
        planned_ids = [raw_new_ids]
    else:
        planned_ids = list(raw_new_ids)
    if args.yes:
        if (
            args.expected_source_sha256 is None
            or args.expected_player_sha256 is None
            or args.expected_plan_sha256 is None
            or planned_ids is None
            or len(planned_ids) != args.count
        ):
            raise ValueError(
                "--yesによるコピー保存には事前検証で得た"
                "--expected-source-sha256、--expected-player-sha256、"
                "--expected-plan-sha256、体数分の--new-instance-idが必要です"
            )
    session = _open(args)
    _verify_expected_source(session, args.expected_source_sha256)
    _verify_expected_player(session, args.expected_player_sha256)
    results = session.duplicate_pals(
        args.instance_id,
        args.count,
        new_instance_ids=planned_ids,
    )
    normalized_source_id = normalize_uid(args.instance_id)
    source_matches = [
        record for record in session.records
        if normalize_uid(record.instance_id) == normalized_source_id
    ]
    if len(source_matches) != 1:
        raise ValueError("複製元パルを事前検証後に一意に確認できません")
    source_full_snapshot = session._snapshot_record(source_matches[0])
    source_snapshot = {
        "instance_id": normalized_source_id,
        "character_id": source_full_snapshot.get("character_id"),
        "nickname": source_full_snapshot.get("nickname"),
        "level": source_full_snapshot.get("level"),
        "exp": source_full_snapshot.get("exp"),
        "hp": source_full_snapshot.get("hp"),
        "passive_skills": list(source_full_snapshot.get("passive_skills", ())),
    }
    source_snapshot_sha256 = sha256_bytes(
        json.dumps(
            source_snapshot,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    changes = session.changes()
    if not args.json_output:
        _print_diff(changes)
        print(
            "複製先: "
            f"{len(results)}体"
        )
        for result in results:
            print(
                f"  instance={result.new_instance_id}, "
                f"container={result.target_container_id}, slot={result.slot_index}"
            )
    duplicate_payloads = [
        {
            "source_instance_id": result.source_instance_id,
            "new_instance_id": result.new_instance_id,
            "target_container_id": result.target_container_id,
            "slot_index": result.slot_index,
        }
        for result in results
    ]
    plan_sha256 = sha256_bytes(
        json.dumps(
            duplicate_payloads,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    if args.expected_plan_sha256 is not None:
        if not re.fullmatch(r"[0-9A-Fa-f]{64}", args.expected_plan_sha256):
            raise ValueError(
                "--expected-plan-sha256には64桁のSHA-256を指定してください"
            )
        if args.expected_plan_sha256.casefold() != plan_sha256.casefold():
            from .session import SourceChangedError

            raise SourceChangedError(
                "事前検証後に一括複製のID・コンテナ・スロット計画が変化しました。"
                "保存を中止します"
            )
    if not _should_apply(args, quiet=args.json_output):
        if args.json_output:
            payload = _operation_result_payload(
                "duplicate-pal",
                status="dry_run",
                applied=False,
                session=session,
                changes=changes,
            )
            payload["duplicate_count"] = len(duplicate_payloads)
            payload["duplicates"] = duplicate_payloads
            payload["duplicate_plan_sha256"] = plan_sha256
            payload["source_snapshot"] = source_snapshot
            payload["source_snapshot_sha256"] = source_snapshot_sha256
            if len(duplicate_payloads) == 1:
                payload["duplicate"] = duplicate_payloads[0]
            print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        else:
            print("dry-run完了。Level.savは変更していません。")
        return 0
    saved = session.save(force_server_running=args.force_server_running)
    if args.json_output:
        payload = _operation_result_payload(
            "duplicate-pal",
            status="saved",
            applied=True,
            session=session,
            changes=changes,
            saved_path=saved,
        )
        payload["duplicate_count"] = len(duplicate_payloads)
        payload["duplicates"] = duplicate_payloads
        payload["duplicate_plan_sha256"] = plan_sha256
        payload["source_snapshot"] = source_snapshot
        payload["source_snapshot_sha256"] = source_snapshot_sha256
        if len(duplicate_payloads) == 1:
            payload["duplicate"] = duplicate_payloads[0]
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"保存しました: {saved}")
    return 0


def command_delete_pals(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    raw_instance_ids = args.instance_id
    if isinstance(raw_instance_ids, str):
        instance_ids = [raw_instance_ids]
    else:
        instance_ids = list(raw_instance_ids or ())
    if not 1 <= len(instance_ids) <= config.max_duplicate_count:
        raise ValueError(
            "--instance-idは1～"
            f"{config.max_duplicate_count}件の範囲で指定してください"
        )
    if args.yes and (
        args.expected_source_sha256 is None
        or args.expected_player_sha256 is None
        or args.expected_plan_sha256 is None
    ):
        raise ValueError(
            "--yesによる削除保存には事前検証で得た"
            "--expected-source-sha256、--expected-player-sha256、"
            "--expected-plan-sha256が必要です"
        )

    session = _open(args)
    _verify_expected_source(session, args.expected_source_sha256)
    _verify_expected_player(session, args.expected_player_sha256)
    results = session.delete_pals(instance_ids)
    changes = session.changes()
    deletion_payloads = [result.to_dict() for result in results]
    plan_sha256 = sha256_bytes(
        json.dumps(
            deletion_payloads,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    if args.expected_plan_sha256 is not None:
        if not re.fullmatch(r"[0-9A-Fa-f]{64}", args.expected_plan_sha256):
            raise ValueError(
                "--expected-plan-sha256には64桁のSHA-256を指定してください"
            )
        if args.expected_plan_sha256.casefold() != plan_sha256.casefold():
            from .session import SourceChangedError

            raise SourceChangedError(
                "事前検証後に一括削除の対象または参照位置計画が変化しました。"
                "保存を中止します"
            )

    if not args.json_output:
        _print_diff(changes)
        print(f"削除対象: {len(deletion_payloads)}体")
        for item in deletion_payloads:
            print(
                f"  instance={item['instance_id']}, "
                f"character={item['character_id']}, location={item['location']}, "
                f"container={item['target_container_id']}, slot={item['slot_index']}"
            )

    if not _should_apply(args, quiet=args.json_output):
        if args.json_output:
            payload = _operation_result_payload(
                "delete-pals",
                status="dry_run",
                applied=False,
                session=session,
                changes=changes,
            )
            payload["deletion_count"] = len(deletion_payloads)
            payload["deletions"] = deletion_payloads
            payload["delete_plan_sha256"] = plan_sha256
            print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        else:
            print("dry-run完了。Level.savは変更していません。")
        return 0

    saved = session.save(force_server_running=args.force_server_running)
    if args.json_output:
        payload = _operation_result_payload(
            "delete-pals",
            status="saved",
            applied=True,
            session=session,
            changes=changes,
            saved_path=saved,
        )
        payload["deletion_count"] = len(deletion_payloads)
        payload["deletions"] = deletion_payloads
        payload["delete_plan_sha256"] = plan_sha256
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"保存しました: {saved}")
    return 0


def command_gui(args: argparse.Namespace) -> int:
    from .gui import launch_gui

    return launch_gui(
        initial_save=args.save,
        initial_uid=args.uid,
        smoke_test=args.smoke_test,
    )


COMMANDS = {
    "list-worlds": command_list_worlds,
    "list-users": command_list_users,
    "scan": command_scan,
    "find-player": command_find_player,
    "list-pals": command_list_pals,
    "export-pals": command_export_pals,
    "import-pals": command_import_pals,
    "create-backup": command_create_backup,
    "catalog-status": command_catalog_status,
    "scan-new-elements": command_scan_new_elements,
    "ui-catalog": command_ui_catalog,
    "maximize-json": command_maximize_json,
    "optimize-passives-json": command_optimize_passives_json,
    "duplicate-pal": command_duplicate_pal,
    "delete-pals": command_delete_pals,
    "gui": command_gui,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    if args.command is None:
        from .gui import launch_gui

        return launch_gui(initial_uid=DEFAULT_TARGET_UID)
    try:
        if hasattr(args, "uid") and args.uid:
            normalize_uid(args.uid)
        return COMMANDS[args.command](args)
    except KeyboardInterrupt:
        print("キャンセルしました。", file=sys.stderr)
        return 130
    except Exception as exc:
        logger.error("%s", exc)
        if getattr(args, "json_output", False):
            print(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "command": args.command,
                        "status": "error",
                        "applied": False,
                        "error": {
                            "type": type(exc).__name__,
                            "message": str(exc),
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        if args.verbose or os.environ.get("PAL_UID_EDITOR_DEBUG") == "1":
            traceback.print_exc()
        return 1


__all__ = ["build_parser", "main"]
