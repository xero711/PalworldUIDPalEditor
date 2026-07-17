from __future__ import annotations

import copy
import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .catalog import CatalogAudit, GameDataCatalog, load_game_data_catalog
from .codec import DecodedSave, decode_save, sha256_bytes, validate_encoded_save
from .config import TOOL_VERSION, ToolConfig
from .deletion import (
    DeletePalResult,
    PalDeletionError,
    assert_pal_references_absent,
    delete_owned_pals,
)
from .duplication import (
    DuplicatePalResult,
    PalBoxFullError,
    PalDuplicationError,
    duplicate_owned_pal,
    pal_box_free_slot_count,
)
from .identifiers import normalize_uid, recursive_find_uid_paths, try_normalize_uid
from .pals import PalRecord, extract_owned_pals
from .properties import WORK_SUITABILITY_ORDER
from .properties import array_values, json_safe, property_scalar
from .safety import (
    ServerProcessStatus,
    atomic_write_validated,
    create_backup,
    detect_palserver_processes,
    resolve_level_path,
)


logger = logging.getLogger(__name__)
LogCallback = Callable[[str], None]


class SessionError(RuntimeError):
    pass


class ServerRunningError(SessionError):
    pass


class SourceChangedError(SessionError):
    pass


class SaveVerificationError(SessionError):
    pass


def _world_data(document: DecodedSave) -> dict[str, Any]:
    try:
        value = document.gvas.properties["worldSaveData"]["value"]
    except (KeyError, TypeError) as exc:
        raise SessionError("worldSaveDataが見つからないか、形式が正しくありません") from exc
    if not isinstance(value, dict):
        raise SessionError("worldSaveData.valueがマッピング形式ではありません")
    return value


def _character_entries(world: dict[str, Any]) -> list[Any]:
    value = world.get("CharacterSaveParameterMap", {}).get("value", [])
    return value if isinstance(value, list) else list(value or ())


def _entry_instance_id(entry: Any) -> str | None:
    if not isinstance(entry, dict):
        return None
    key = entry.get("key", {})
    if not isinstance(key, dict):
        return None
    for name in ("PalInstanceId", "InstanceId"):
        prop = key.get(name)
        if isinstance(prop, dict):
            prop = prop.get("value")
        normalized = try_normalize_uid(prop)
        if normalized:
            return normalized
    return None


def _protected_entry_key(index: int, entry: Any) -> str:
    """Return a position-bound key for one immutable character-map entry.

    Instance IDs are expected to be unique in a healthy save, but a safety
    verifier must not assume that when deciding whether unrelated data changed.
    Including the original array index prevents duplicate IDs from collapsing
    in the digest map and deliberately treats reordering as a protected change.
    Normal edits mutate entries in place and Pal duplication appends at the end.
    """

    instance_id = _entry_instance_id(entry) or "MISSING_INSTANCE_ID"
    return f"index:{index}:instance:{instance_id}"


def semantic_digest(value: Any) -> str:
    payload = json.dumps(
        json_safe(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8", "surrogatepass")
    return hashlib.sha256(payload).hexdigest().upper()


_PALWORLD_1_0_FIELD_TOKENS = (
    "awak",
    "mutation",
    "friendship",
    "favorite",
    "skin",
    "expedition",
    "worksuitability",
    "partnerskill",
)


def _field_summary(value: Any) -> dict[str, Any]:
    prop_type = value.get("type") if isinstance(value, dict) else None
    scalar = property_scalar(value, value)
    if isinstance(scalar, dict):
        rendered: Any = {"kind": "object", "keys": list(scalar)[:25]}
    elif isinstance(scalar, (list, tuple)):
        rendered = {"kind": "array", "count": len(scalar)}
    else:
        rendered = json_safe(scalar)
    return {"property_type": prop_type, "value": rendered}


def _find_palworld_1_0_fields(
    value: Any,
    *,
    root: str,
    max_results: int = 1000,
) -> list[dict[str, Any]]:
    """Find known 1.0-era keys without mutating or expanding their wrappers."""

    results: list[dict[str, Any]] = []

    def visit(node: Any, path: str) -> None:
        if len(results) >= max_results:
            return
        if isinstance(node, dict):
            for key, item in node.items():
                child_path = f"{path}.{key}"
                folded = str(key).casefold()
                if any(token in folded for token in _PALWORLD_1_0_FIELD_TOKENS):
                    results.append(
                        {"path": child_path, "field": str(key), **_field_summary(item)}
                    )
                    if len(results) >= max_results:
                        return
                visit(item, child_path)
        elif isinstance(node, (list, tuple)):
            for index, item in enumerate(node):
                visit(item, f"{path}[{index}]")
                if len(results) >= max_results:
                    return

    visit(value, root)
    return results


@dataclass(slots=True)
class RoundTripReport:
    gvas_identical: bool
    source_gvas_sha256: str
    written_gvas_sha256: str
    compressed_size: int
    reparsed: bool


@dataclass(slots=True)
class SaveSession:
    level_path: Path
    target_uid: str
    config: ToolConfig
    catalog: GameDataCatalog
    level: DecodedSave
    player: DecodedSave | None
    records: list[PalRecord]
    opening_backup: Path | None
    server_status: ServerProcessStatus
    baseline_gvas_roundtrip_identical: bool
    catalog_audit: CatalogAudit | None = None
    log_callback: LogCallback | None = field(default=None, repr=False)
    baseline_snapshots: dict[str, dict[str, Any]] = field(default_factory=dict)
    protected_entry_digests: dict[str, str] = field(default_factory=dict)
    duplicated_pals: dict[str, DuplicatePalResult] = field(default_factory=dict)
    deleted_pals: dict[str, DeletePalResult] = field(default_factory=dict)
    last_save_backup: Path | None = None

    @property
    def save_folder(self) -> Path:
        return self.level_path.parent

    @property
    def player_path(self) -> Path:
        return self.save_folder / "Players" / f"{self.target_uid}.sav"

    @property
    def player_source_sha256(self) -> str:
        return self.player.source_sha256 if self.player is not None else "MISSING"

    def _verify_player_source(self) -> None:
        path = self.player_path
        if self.player is None:
            if path.exists():
                raise SourceChangedError(
                    "読み込み後に対象プレイヤーセーブが作成されました。再読み込みしてください"
                )
            return
        if not path.is_file() or sha256_bytes(path.read_bytes()) != self.player.source_sha256:
            raise SourceChangedError(
                "読み込み後に対象プレイヤーセーブが変更されました。再読み込みしてください"
            )

    @property
    def world(self) -> dict[str, Any]:
        return _world_data(self.level)

    @property
    def editable_records(self) -> list[PalRecord]:
        return [
            record
            for record in self.records
            if not record.readonly and record.owner_uid == self.target_uid
        ]

    def _log(self, message: str, *args: Any) -> None:
        rendered = message % args if args else message
        logger.info(rendered)
        if self.log_callback:
            try:
                self.log_callback(rendered)
            except Exception:
                # Diagnostics must never alter or partially interrupt a staged
                # save transaction.  Keep the callback failure in the normal
                # logger, which is independent from the GUI callback.
                logger.exception("ログコールバックへの出力に失敗しました")

    @classmethod
    def open(
        cls,
        save: str | Path,
        target_uid: Any,
        *,
        config: ToolConfig | None = None,
        catalog: GameDataCatalog | None = None,
        backup_before_open: bool = True,
        fast_read_only: bool = False,
        log_callback: LogCallback | None = None,
    ) -> "SaveSession":
        if fast_read_only and backup_before_open:
            raise ValueError(
                "高速読取専用モードでは開始時バックアップを作成できません"
            )
        config = config or ToolConfig()
        config.validate()
        target = normalize_uid(target_uid)
        level_path = resolve_level_path(save)
        server_status = detect_palserver_processes()

        def announce(text: str) -> None:
            logger.info(text)
            if log_callback:
                log_callback(text)

        announce(f"ツールバージョン: {TOOL_VERSION}")
        announce(f"Level.sav: {level_path}")
        if server_status.should_warn:
            if server_status.running:
                announce(
                    "警告: PalServerが起動中です: "
                    + "、".join(server_status.detected_names)
                )
            else:
                announce(
                    "警告: PalServerのプロセス状態を確認できません: "
                    + str(server_status.error)
                )

        backup_path = None
        if backup_before_open:
            backup_path = create_backup(level_path)
            announce(f"開始時バックアップ: {backup_path}")

        level = decode_save(level_path)
        announce(
            f"セーブ形式: {level.save_format}; 圧縮前={level.compressed_size}; "
            f"展開後={level.decompressed_size}"
        )
        announce("GVAS読み込み: 成功; Int64Property/UInt64Property: 対応済み")
        if fast_read_only:
            # This session is used only to populate the GUI.  Setting the
            # round-trip gate to false makes any accidental save fail closed.
            # The normal import dry-run and commit paths reopen the source in
            # fully verified mode before they can write anything.
            baseline_roundtrip = False
            announce(
                "高速読取専用モード: 保存用ラウンドトリップ検証は保存前に実行します"
            )
        else:
            baseline_roundtrip = level.gvas_roundtrip_is_identical()
            announce(
                "無変更GVASラウンドトリップ: "
                + (
                    "バイト単位で一致"
                    if baseline_roundtrip
                    else "不一致（保存を無効化）"
                )
            )

        player_path = level_path.parent / "Players" / f"{target}.sav"
        player = decode_save(player_path) if player_path.is_file() else None
        if player is None:
            announce(f"警告: 対象プレイヤーのセーブが見つかりません: {player_path}")

        selected_catalog = catalog or load_game_data_catalog()
        catalog_audit = None if fast_read_only else selected_catalog.audit(level_path)
        counts = selected_catalog.counts
        announce(
            "ゲームデータカタログ: "
            f"{selected_catalog.catalog_id or 'バージョン情報なし'}; "
            f"Palworld={selected_catalog.palworld_version or '不明'}; "
            f"キャラクター={counts['characters']}; パッシブ={counts['passives']}; "
            f"アクティブ={counts['active_skills']}"
        )
        if catalog_audit is None:
            announce("カタログ整合性／ビルド: 保存前の完全検証で確認します")
        else:
            announce(
                "カタログ整合性／ビルド: "
                + (
                    "正常"
                    if catalog_audit.ok
                    else "失敗: " + "; ".join(catalog_audit.errors)
                )
            )
            for warning in catalog_audit.warnings:
                announce(f"警告: {warning}")

        records = extract_owned_pals(
            level.gvas,
            player.gvas if player else None,
            target,
            include_base_workers=config.include_inferred_base_workers,
        )
        editable_count = sum(
            not item.readonly and item.owner_uid == target for item in records
        )
        announce(
            f"対象UIDのパルを{len(records)}体検出しました"
            f"（編集可能={editable_count}, "
            f"読取専用／推定={len(records) - editable_count}）"
        )
        # Inferred guild/base workers are displayed for investigation but are
        # read-only and must receive the same non-target integrity guarantee.
        editable_entry_indexes = {
            record.entry_index
            for record in records
            if not record.readonly and record.owner_uid == target
        }
        protected: dict[str, str] = {}
        if not fast_read_only:
            for index, entry in enumerate(_character_entries(_world_data(level))):
                if index not in editable_entry_indexes:
                    protected[_protected_entry_key(index, entry)] = semantic_digest(entry)

        result = cls(
            level_path=level_path,
            target_uid=target,
            config=config,
            catalog=selected_catalog,
            catalog_audit=catalog_audit,
            level=level,
            player=player,
            records=records,
            opening_backup=backup_path,
            server_status=server_status,
            baseline_gvas_roundtrip_identical=baseline_roundtrip,
            log_callback=log_callback,
            protected_entry_digests=protected,
        )
        if not fast_read_only:
            result.capture_baseline()
        return result

    def refresh_records(self, level: DecodedSave | None = None) -> list[PalRecord]:
        source = level or self.level
        self.records = extract_owned_pals(
            source.gvas,
            self.player.gvas if self.player else None,
            self.target_uid,
            include_base_workers=self.config.include_inferred_base_workers,
        )
        return self.records

    def duplicate_pal(
        self,
        instance_id: Any,
        *,
        new_instance_id: Any | None = None,
    ) -> DuplicatePalResult:
        """Create one unsaved copy of an editable Pal in the target PalBox."""

        planned = None if new_instance_id is None else (new_instance_id,)
        return self.duplicate_pals(
            instance_id,
            1,
            new_instance_ids=planned,
        )[0]

    def duplicate_pals(
        self,
        instance_id: Any,
        count: int,
        *,
        new_instance_ids: Any | None = None,
    ) -> list[DuplicatePalResult]:
        """Stage ``count`` copies and commit them to this session atomically.

        The graph mutation is staged on a deep copy.  The live session is only
        replaced after every copy is uniquely identifiable, editable, owned by
        this session's target player, and placed in the declared PalBox slot.
        Therefore a full box, colliding planned ID, or later-copy verification
        failure cannot leave an earlier copy in the live session.
        """

        from .codec import clone_gvas

        if isinstance(count, bool) or not isinstance(count, int):
            raise ValueError("複製数は整数で指定してください")
        if not 1 <= count <= self.config.max_duplicate_count:
            raise ValueError(
                "複製数は1～"
                f"{self.config.max_duplicate_count}の範囲で指定してください"
            )
        planned_ids: tuple[str, ...] | None = None
        if new_instance_ids is not None:
            if isinstance(new_instance_ids, (str, bytes)):
                supplied = (new_instance_ids,)
            else:
                try:
                    supplied = tuple(new_instance_ids)
                except TypeError as exc:
                    raise ValueError("複製先インスタンスIDは一覧で指定してください") from exc
            if len(supplied) != count:
                raise ValueError(
                    "複製数と複製先インスタンスIDの件数が一致しません: "
                    f"複製数={count}, ID数={len(supplied)}"
                )
            planned_ids = tuple(normalize_uid(value) for value in supplied)
            if len(set(planned_ids)) != len(planned_ids):
                raise ValueError("複製先インスタンスID一覧に重複があります")

        source_id = normalize_uid(instance_id)
        available_slots = pal_box_free_slot_count(
            self.level.gvas,
            self.player.gvas if self.player else None,
        )
        if count > available_slots:
            raise PalBoxFullError(
                "対象プレイヤーのパルボックス空き数が一括複製数より少ないため"
                f"処理できません（要求={count}体、空き={available_slots}枠）"
            )
        staged_gvas = clone_gvas(self.level.gvas)
        staged_records = extract_owned_pals(
            staged_gvas,
            self.player.gvas if self.player else None,
            self.target_uid,
            include_base_workers=self.config.include_inferred_base_workers,
        )
        results: list[DuplicatePalResult] = []
        for index in range(count):
            duplication_options: dict[str, Any] = {}
            if planned_ids is not None:
                planned_id = planned_ids[index]
                duplication_options["uuid_factory"] = (
                    lambda value=planned_id: value
                )
            result = duplicate_owned_pal(
                staged_gvas,
                self.player.gvas if self.player else None,
                staged_records,
                self.target_uid,
                source_id,
                **duplication_options,
            )
            results.append(result)
            # duplicate_owned_pal scans the staged graph for occupied IDs and
            # slots itself.  Its source lookup only needs this record list, so
            # append the verified new record and avoid a second full extraction
            # per copy.  One complete extraction below remains authoritative.
            staged_records.append(result.record)

        refreshed = extract_owned_pals(
            staged_gvas,
            self.player.gvas if self.player else None,
            self.target_uid,
            include_base_workers=self.config.include_inferred_base_workers,
        )
        for result in results:
            new_id = normalize_uid(result.new_instance_id)
            matches = [record for record in refreshed if record.instance_id == new_id]
            if len(matches) != 1:
                raise SaveVerificationError(
                    "複製後のパルを一意に確認できません: "
                    f"{new_id}（検出数={len(matches)}）"
                )
            created = matches[0]
            if (
                created.readonly
                or created.owner_uid != self.target_uid
                or created.location != "PalBox"
                or created.container_id != normalize_uid(result.target_container_id)
                or created.slot_index != result.slot_index
            ):
                raise SaveVerificationError(
                    "複製後の所有者またはパルボックス配置を検証できません: "
                    f"{new_id}"
                )
        ids = [record.instance_id for record in refreshed]
        if len(ids) != len(set(ids)):
            raise SaveVerificationError(
                "複製後に重複したパルインスタンスIDを検出しました"
            )

        self.level.gvas = staged_gvas
        self.records = refreshed
        tracked_results = {
            normalize_uid(result.new_instance_id): result for result in results
        }
        self.duplicated_pals.update(tracked_results)
        for result in results:
            new_id = normalize_uid(result.new_instance_id)
            self._log(
                "パルをパルボックスへ複製しました（未保存）: "
                "元=%s; 新規=%s; コンテナ=%s; スロット=%s",
                source_id,
                new_id,
                normalize_uid(result.target_container_id),
                result.slot_index,
            )
        self._log("一括複製をメモリ上で完了しました（未保存）: %s体", count)
        return results

    def _shift_protected_entries_after_deletion(
        self, removed_entry_indexes: set[int]
    ) -> dict[str, str]:
        """Shift only the position keys displaced by an authorized deletion.

        The stored digests are never recalculated from the staged graph.  This
        preserves the original non-target integrity boundary while allowing
        later entries to move left by exactly the number of deleted editable
        entries that preceded them.
        """

        shifted: dict[str, str] = {}
        ordered_removed = sorted(removed_entry_indexes)
        for key, digest in self.protected_entry_digests.items():
            try:
                prefix, index_text, marker, instance_id = key.split(":", 3)
                old_index = int(index_text)
            except (TypeError, ValueError) as exc:
                raise SaveVerificationError(
                    f"保護対象CharacterSaveParameterMapキーが不正です: {key}"
                ) from exc
            if prefix != "index" or marker != "instance":
                raise SaveVerificationError(
                    f"保護対象CharacterSaveParameterMapキーが不正です: {key}"
                )
            if old_index in removed_entry_indexes:
                raise SaveVerificationError(
                    "削除対象に保護されたCharacterSaveParameterMap項目が含まれています: "
                    f"{key}"
                )
            displacement = sum(index < old_index for index in ordered_removed)
            new_key = f"index:{old_index - displacement}:instance:{instance_id}"
            if new_key in shifted:
                raise SaveVerificationError(
                    f"削除後の保護対象キーが重複しました: {new_key}"
                )
            shifted[new_key] = digest
        return shifted

    def delete_pals(self, instance_ids: Any) -> list[DeletePalResult]:
        """Stage a bounded, all-or-none deletion of exactly owned Pals."""

        from .codec import clone_gvas

        if isinstance(instance_ids, (str, bytes)):
            raise ValueError("削除対象InstanceIdは一覧で指定してください")
        try:
            supplied = tuple(instance_ids)
        except TypeError as exc:
            raise ValueError("削除対象InstanceIdは一覧で指定してください") from exc
        if not supplied:
            raise ValueError("削除対象パルを1体以上指定してください")
        if len(supplied) > self.config.max_duplicate_count:
            raise ValueError(
                "一括削除数は1～"
                f"{self.config.max_duplicate_count}の範囲で指定してください"
            )
        requested = tuple(sorted(normalize_uid(value) for value in supplied))
        if len(set(requested)) != len(requested):
            raise ValueError("削除対象InstanceIdが重複しています")

        # Existing in-memory edits may touch editable records, but protected
        # entries must still match the opening baseline before deletion starts.
        self._verify_protected_entries(self.level)
        baseline_ids = set(self.baseline_snapshots)
        tracked_additions = set(self.duplicated_pals)
        untracked = set(requested) - baseline_ids - tracked_additions
        if untracked:
            raise SaveVerificationError(
                "追跡されていないパルは削除できません: " + ", ".join(sorted(untracked))
            )

        staged_gvas = clone_gvas(self.level.gvas)
        staged_records = extract_owned_pals(
            staged_gvas,
            self.player.gvas if self.player else None,
            self.target_uid,
            include_base_workers=self.config.include_inferred_base_workers,
        )
        results = delete_owned_pals(
            staged_gvas,
            staged_records,
            self.target_uid,
            requested,
        )
        refreshed = extract_owned_pals(
            staged_gvas,
            self.player.gvas if self.player else None,
            self.target_uid,
            include_base_workers=self.config.include_inferred_base_workers,
        )
        refreshed_ids = [record.instance_id for record in refreshed]
        if len(refreshed_ids) != len(set(refreshed_ids)):
            raise SaveVerificationError(
                "削除後に重複したパルインスタンスIDを検出しました"
            )
        remaining = set(requested) & set(refreshed_ids)
        if remaining:
            raise SaveVerificationError(
                "削除後の抽出結果に対象パルが残っています: "
                + ", ".join(sorted(remaining))
            )
        before_ids = {record.instance_id for record in staged_records}
        if set(refreshed_ids) != before_ids - set(requested):
            raise SaveVerificationError(
                "削除対象以外の所有パル集合が変化したため、全件を取り消しました"
            )

        removed_indexes = {result.character_entry_index for result in results}
        shifted_protected = self._shift_protected_entries_after_deletion(
            removed_indexes
        )
        tracked_deletions = dict(self.deleted_pals)
        tracked_duplicates = dict(self.duplicated_pals)
        for result in results:
            instance_id = result.instance_id
            if instance_id in tracked_duplicates:
                # Adding and then deleting the same unsaved Pal is a net-zero
                # identity change and must not become an authorized removal.
                del tracked_duplicates[instance_id]
            else:
                tracked_deletions[instance_id] = result

        staged_document = copy.copy(self.level)
        staged_document.gvas = staged_gvas
        self._verify_protected_entries(
            staged_document,
            expected_digests=shifted_protected,
        )
        self.level.gvas = staged_gvas
        self.records = refreshed
        self.protected_entry_digests = shifted_protected
        self.duplicated_pals = tracked_duplicates
        self.deleted_pals = tracked_deletions
        for result in results:
            self._log(
                "パルを削除しました（未保存）: instance=%s; character=%s; "
                "location=%s; container=%s; slot=%s; guild=%s",
                result.instance_id,
                result.character_id,
                result.location,
                result.target_container_id,
                result.slot_index,
                result.group_id,
            )
        self._log("一括削除をメモリ上で完了しました（未保存）: %s体", len(results))
        return results

    def _snapshot_record(
        self,
        record: PalRecord,
        *,
        include_catalog_metadata: bool = True,
    ) -> dict[str, Any]:
        from .editing import snapshot_pal

        snapshot = snapshot_pal(record, self.catalog)
        if not include_catalog_metadata:
            return snapshot
        passive_metadata: list[dict[str, Any]] = []
        for skill in snapshot.get("passive_skills", ()):
            passive_metadata.append(
                {
                    "id": skill,
                    "name": self.catalog.passive_name(str(skill)),
                    "world_tree": self.catalog.is_world_tree_passive(str(skill)),
                    "mutation": self.catalog.is_mutation_passive(str(skill)),
                    "data": json_safe(self.catalog.passive_data(str(skill))),
                }
            )
        active_ids = list(snapshot.get("active_skills", ()))
        mastered_ids = list(snapshot.get("mastered_skills", ()))
        snapshot["catalog_metadata"] = {
            "character_name": self.catalog.character_name(
                str(snapshot.get("character_id", ""))
            ),
            "character": json_safe(
                self.catalog.character_data(str(snapshot.get("character_id", "")))
            ),
            "passive_skills": passive_metadata,
            "active_skills": [
                {
                    "id": skill,
                    "name": self.catalog.active_name(str(skill)),
                    "data": json_safe(self.catalog.active_data(str(skill))),
                }
                for skill in active_ids
            ],
            "mastered_skills": [
                {
                    "id": skill,
                    "name": self.catalog.active_name(str(skill)),
                    "data": json_safe(self.catalog.active_data(str(skill))),
                }
                for skill in mastered_ids
            ],
            "learnset": json_safe(
                self.catalog.learnset(str(snapshot.get("character_id", "")))
            ),
        }
        return snapshot

    def unknown_catalog_ids(self) -> dict[str, list[str]]:
        characters: set[str] = set()
        passives: set[str] = set()
        active: set[str] = set()
        for record in self.records:
            if record.character_id and not self.catalog.is_known_character(
                record.character_id
            ):
                characters.add(record.character_id)
            for skill in record.passive_skills:
                if not self.catalog.is_known_passive(skill):
                    passives.add(skill)
            for skill in record.active_skills:
                if not self.catalog.is_known_active(skill):
                    active.add(skill)
            for skill in array_values(record.save_parameter.get("MasteredWaza")):
                if isinstance(skill, str) and not self.catalog.is_known_active(skill):
                    active.add(skill)
        return {
            "characters": sorted(characters, key=str.casefold),
            "passives": sorted(passives, key=str.casefold),
            "active_skills": sorted(active, key=str.casefold),
        }

    def player_palworld_1_0_fields(self) -> list[dict[str, Any]]:
        if self.player is None:
            return []
        return _find_palworld_1_0_fields(
            self.player.gvas.properties,
            root=".player",
        )

    def scan_palworld_1_0_fields(
        self, *, max_results: int = 1000
    ) -> dict[str, list[dict[str, Any]]]:
        player_limit = max(1, max_results // 4)
        player = (
            _find_palworld_1_0_fields(
                self.player.gvas.properties,
                root=".player",
                max_results=player_limit,
            )
            if self.player is not None
            else []
        )
        level = _find_palworld_1_0_fields(
            self.level.gvas.properties,
            root=".level",
            max_results=max(0, max_results - len(player)),
        )
        return {"player": player, "level": level}

    def capture_baseline(self) -> None:
        self.baseline_snapshots = {
            record.instance_id: self._snapshot_record(
                record,
                include_catalog_metadata=False,
            )
            for record in self.records
        }

    def snapshots(self) -> dict[str, dict[str, Any]]:
        return {
            record.instance_id: self._snapshot_record(
                record,
                include_catalog_metadata=False,
            )
            for record in self.records
        }

    def changes(self) -> list[dict[str, Any]]:
        current = self.snapshots()
        changes: list[dict[str, Any]] = []
        nonsemantic = {"readonly_metadata", "catalog_metadata", "readonly_fields"}
        for instance_id, after in current.items():
            before = self.baseline_snapshots.get(instance_id)
            if before is None:
                duplication = self.duplicated_pals.get(instance_id)
                after_fields = after.get("fields", after)
                created_fields = {
                    key: value
                    for key, value in after_fields.items()
                    if key not in nonsemantic
                }
                created_fields["source_instance_id"] = (
                    duplication.source_instance_id
                    if duplication is not None
                    else None
                )
                changes.append(
                    {
                        "operation": "add",
                        "pal_instance_id": instance_id,
                        "character_id": after.get("character_id", ""),
                        "field": "パル複製（新規）",
                        "before": None,
                        "after": created_fields,
                    }
                )
                continue
            before_fields = before.get("fields", before)
            after_fields = after.get("fields", after)
            keys = sorted((set(before_fields) | set(after_fields)) - nonsemantic)
            for key in keys:
                if before_fields.get(key) != after_fields.get(key):
                    changes.append(
                        {
                            "pal_instance_id": instance_id,
                            "character_id": after_fields.get("character_id", ""),
                            "field": key,
                            "before": before_fields.get(key),
                            "after": after_fields.get(key),
                        }
                    )
        removed_ids = set(self.baseline_snapshots) - set(current)
        for instance_id in sorted(removed_ids):
            deletion = self.deleted_pals.get(instance_id)
            if deletion is None:
                # save() rejects an untracked removal before consuming this
                # diff.  Keeping it out of the user-facing result avoids
                # presenting a damaged in-memory state as authorized work.
                continue
            before = self.baseline_snapshots[instance_id]
            before_fields = before.get("fields", before)
            deleted_fields = {
                key: value
                for key, value in before_fields.items()
                if key not in nonsemantic
            }
            changes.append(
                {
                    "operation": "delete",
                    "pal_instance_id": instance_id,
                    "character_id": deletion.character_id,
                    "field": "パル削除",
                    "before": deleted_fields,
                    "after": None,
                }
            )
        return changes

    def _verify_tracked_identity_changes(self) -> None:
        record_ids = [record.instance_id for record in self.records]
        if len(record_ids) != len(set(record_ids)):
            raise SaveVerificationError(
                "重複したパルインスタンスIDがあるため保存できません"
            )
        current_ids = set(record_ids)
        baseline_ids = set(self.baseline_snapshots)
        removed = baseline_ids - current_ids
        authorized_removals = set(self.deleted_pals)
        if removed != authorized_removals:
            raise SaveVerificationError(
                "削除機能を経由せずにパルが消えているため保存できません; "
                f"不足={sorted(removed)}, 許可済み={sorted(authorized_removals)}"
            )
        additions = current_ids - baseline_ids
        authorized = set(self.duplicated_pals)
        if additions != authorized:
            raise SaveVerificationError(
                "複製処理で追跡されていない新規パルがあるため保存できません; "
                f"新規={sorted(additions)}, 許可済み={sorted(authorized)}"
            )

    # Compatibility name retained for callers/tests from the duplication-only
    # session contract.  It now verifies both authorized additions and removals.
    def _verify_tracked_additions(self) -> None:
        self._verify_tracked_identity_changes()

    def find_uid_paths(self, *, max_results: int | None = None) -> list[str]:
        return recursive_find_uid_paths(
            self.level.gvas.properties,
            self.target_uid,
            max_results=max_results,
        )

    def round_trip_report(self) -> RoundTripReport:
        written_gvas = self.level.serialize_gvas()
        compressed = self.level.serialize_sav()
        validate_encoded_save(
            compressed, custom_properties=self.level.custom_properties
        )
        return RoundTripReport(
            gvas_identical=written_gvas == self.level.gvas_bytes,
            source_gvas_sha256=sha256_bytes(self.level.gvas_bytes),
            written_gvas_sha256=sha256_bytes(written_gvas),
            compressed_size=len(compressed),
            reparsed=True,
        )

    def export_payload(
        self,
        *,
        include_catalog_metadata: bool = True,
    ) -> dict[str, Any]:
        try:
            available_slots = pal_box_free_slot_count(
                self.level.gvas,
                self.player.gvas if self.player else None,
            )
            duplication_capacity = {
                "available": True,
                "available_slots": available_slots,
                "configured_maximum": self.config.max_duplicate_count,
                "effective_maximum": min(
                    available_slots,
                    self.config.max_duplicate_count,
                ),
                "reason": None,
            }
        except PalDuplicationError as exc:
            duplication_capacity = {
                "available": False,
                "available_slots": 0,
                "configured_maximum": self.config.max_duplicate_count,
                "effective_maximum": 0,
                "reason": str(exc),
            }
        return {
            "schema_version": 1,
            "tool_version": TOOL_VERSION,
            "target_player_uid": self.target_uid,
            "game_data_catalog": {
                "catalog_id": self.catalog.catalog_id,
                "palworld_version": self.catalog.palworld_version,
                "expected_server_build_id": self.catalog.expected_server_build_id,
                "counts": self.catalog.counts,
                "work_suitability_ids": list(WORK_SUITABILITY_ORDER),
                "audit": self.catalog_audit.to_dict() if self.catalog_audit else None,
            },
            "player_palworld_1_0_fields": self.player_palworld_1_0_fields(),
            "duplication_capacity": duplication_capacity,
            "source": {
                "level_sav": str(self.level_path),
                "source_sha256": self.level.source_sha256,
                "player_sav": str(self.player_path),
                "player_sha256": self.player_source_sha256,
                "save_format": self.level.save_format,
                "compressed_size": self.level.compressed_size,
                "decompressed_size": self.level.decompressed_size,
            },
            "pals": [
                self._snapshot_record(
                    record,
                    include_catalog_metadata=include_catalog_metadata,
                )
                for record in self.records
            ],
        }

    def import_payload(self, payload: dict[str, Any]) -> Any:
        from .editing import apply_import_payload

        source = payload.get("source")
        if source is not None:
            if not isinstance(source, dict):
                raise SessionError(
                    "インポートJSONのsourceはオブジェクト形式である必要があります"
                )
            expected_sha256 = source.get("source_sha256")
            if expected_sha256 is not None:
                if (
                    not isinstance(expected_sha256, str)
                    or len(expected_sha256) != 64
                    or any(character not in "0123456789abcdefABCDEF" for character in expected_sha256)
                ):
                    raise SessionError(
                        "インポートJSONのsource.source_sha256が正しくありません"
                    )
                if expected_sha256.casefold() != self.level.source_sha256.casefold():
                    raise SourceChangedError(
                        "JSONのエクスポート後にLevel.savが変更されたか、別のワールドのJSONです。"
                        "最新のセーブを再読み込みしてから編集し直してください"
                    )
            expected_player_sha256 = source.get("player_sha256")
            if expected_player_sha256 is not None:
                if (
                    expected_player_sha256 != "MISSING"
                    and (
                        not isinstance(expected_player_sha256, str)
                        or len(expected_player_sha256) != 64
                        or any(
                            character not in "0123456789abcdefABCDEF"
                            for character in expected_player_sha256
                        )
                    )
                ):
                    raise SessionError(
                        "インポートJSONのsource.player_sha256が正しくありません"
                    )
                if (
                    not isinstance(expected_player_sha256, str)
                    or expected_player_sha256.casefold()
                    != self.player_source_sha256.casefold()
                ):
                    raise SourceChangedError(
                        "JSONのエクスポート後に対象プレイヤーセーブが変更されました。"
                        "最新のセーブを再読み込みしてください"
                    )

        return apply_import_payload(
            self.records,
            payload,
            target_uid=self.target_uid,
            config=self.config,
            catalog=self.catalog,
        )

    def _verify_protected_entries(
        self,
        candidate: DecodedSave,
        *,
        expected_digests: dict[str, str] | None = None,
    ) -> None:
        expected = (
            self.protected_entry_digests
            if expected_digests is None
            else expected_digests
        )
        actual: dict[str, str] = {}
        for index, entry in enumerate(_character_entries(_world_data(candidate))):
            key = _protected_entry_key(index, entry)
            if key in expected:
                actual[key] = semantic_digest(entry)
        if actual != expected:
            missing = sorted(set(expected) - set(actual))[:5]
            changed = sorted(
                key
                for key in set(actual) & set(expected)
                if actual[key] != expected[key]
            )[:5]
            raise SaveVerificationError(
                "対象外のCharacterSaveParameterMap項目が変更されています; "
                f"不足={missing}, 変更={changed}"
            )

    def save(self, *, force_server_running: bool = False) -> Path:
        self._verify_tracked_identity_changes()
        changes = self.changes()
        if not changes:
            raise SessionError("保存する変更がありません")
        if not self.baseline_gvas_roundtrip_identical:
            raise SaveVerificationError(
                "無変更GVASを再シリアライズした結果がバイト単位で一致しません。"
                "無関係なデータ変更を防ぐため、このセーブは閲覧専用です"
            )
        try:
            current_catalog_audit = self.catalog.audit(self.level_path)
        except Exception as exc:
            raise SaveVerificationError(
                "ゲームデータカタログ／サーバービルド検証を利用または更新できないため、"
                "保存を無効化しました"
            ) from exc
        self.catalog_audit = current_catalog_audit
        if current_catalog_audit is None or not current_catalog_audit.ok:
            audit_errors = (
                current_catalog_audit.errors
                if current_catalog_audit is not None
                else ("カタログ検証結果を利用できません",)
            )
            raise SaveVerificationError(
                "ゲームデータカタログの整合性／サーバービルド検証に失敗したため、"
                "保存を無効化しました: " + "; ".join(audit_errors)
            )

        def verify_runtime_state() -> None:
            status = detect_palserver_processes()
            if (
                self.config.require_server_stopped_for_save
                and status.should_warn
                and not force_server_running
            ):
                detail = "、".join(status.detected_names) if status.running else status.error
                raise ServerRunningError(
                    "保存前にPalServerを停止する必要があります。"
                    + str(detail or "状態不明")
                )
            self._verify_player_source()

        verify_runtime_state()

        current = self.level_path.read_bytes()
        if sha256_bytes(current) != self.level.source_sha256:
            raise SourceChangedError(
                "読み込み後にLevel.savが変更されました。編集を適用する前に再読み込みしてください。"
            )

        backup = create_backup(self.level_path)
        self.last_save_backup = backup
        self._log("保存前バックアップ: %s", backup)
        encoded = self.level.serialize_sav()
        expected = self.snapshots()
        deleted_instance_ids = tuple(sorted(self.deleted_pals))
        deletion_graph_digests = (
            {
                name: semantic_digest(self.world.get(name))
                for name in (
                    "CharacterSaveParameterMap",
                    "CharacterContainerSaveData",
                    "GroupSaveDataMap",
                )
            }
            if deleted_instance_ids
            else {}
        )
        validated: dict[str, Any] = {}

        def writer(path: Path) -> None:
            # Close the race between the initial source check / backup and the
            # atomic writer taking its own fingerprint.  The atomic layer then
            # performs a second fingerprint comparison immediately before
            # replacement, covering changes that occur while validation runs.
            if sha256_bytes(self.level_path.read_bytes()) != self.level.source_sha256:
                raise SourceChangedError(
                    "保存候補を準備している間にLevel.savが変更されました"
                )
            path.write_bytes(encoded)

        def validator(path: Path) -> bool:
            verify_runtime_state()
            candidate = decode_save(path)
            self._verify_protected_entries(candidate)
            if deleted_instance_ids:
                try:
                    assert_pal_references_absent(
                        candidate.gvas, deleted_instance_ids
                    )
                except PalDeletionError as exc:
                    raise SaveVerificationError(
                        "保存候補に削除済みパルの参照が残っています"
                    ) from exc
                candidate_world = _world_data(candidate)
                for name, expected_digest in deletion_graph_digests.items():
                    if semantic_digest(candidate_world.get(name)) != expected_digest:
                        raise SaveVerificationError(
                            "保存候補の削除参照グラフがメモリ上の検証済み結果と"
                            f"一致しません: {name}"
                        )
            candidate_records = extract_owned_pals(
                candidate.gvas,
                self.player.gvas if self.player else None,
                self.target_uid,
                include_base_workers=self.config.include_inferred_base_workers,
            )
            candidate_ids = [item.instance_id for item in candidate_records]
            if len(candidate_ids) != len(set(candidate_ids)):
                raise SaveVerificationError(
                    "保存候補に重複したパルインスタンスIDがあります"
                )
            actual = {
                item.instance_id: self._snapshot_record(
                    item,
                    include_catalog_metadata=False,
                )
                for item in candidate_records
            }
            if set(actual) != set(expected):
                missing = sorted(set(expected) - set(actual))[:5]
                extra = sorted(set(actual) - set(expected))[:5]
                raise SaveVerificationError(
                    "保存候補の対象UID関連パル集合が一致しません; "
                    f"不足={missing}, 余分={extra}"
                )
            for instance_id, snapshot in expected.items():
                if actual.get(instance_id) != snapshot:
                    raise SaveVerificationError(
                        f"保存後のパル検証に失敗しました: {instance_id}"
                    )
            candidate_gvas = candidate.serialize_gvas()
            if candidate_gvas != candidate.gvas_bytes:
                raise SaveVerificationError(
                    "編集後GVASの再解析ラウンドトリップがバイト単位で一致しません"
                )
            if self.config.verify_round_trip_before_replace:
                # A second compression/decompression pass must remain valid.
                reparsed = candidate.serialize_sav()
                validate_encoded_save(
                    reparsed, custom_properties=candidate.custom_properties
                )
            validated["level"] = candidate
            validated["records"] = candidate_records
            return True

        result = atomic_write_validated(
            self.level_path,
            writer,
            validator,
            before_replace=verify_runtime_state,
        )
        self._log("安全に置き換えて保存しました: %s", result)
        # The exact candidate installed by os.replace was already decoded and
        # fully verified while it was still a temporary file. Reuse it instead
        # of introducing a misleading post-replace failure path.
        candidate = validated.get("level")
        candidate_records = validated.get("records")
        if not isinstance(candidate, DecodedSave) or not isinstance(
            candidate_records, list
        ):
            raise SaveVerificationError(
                "内部エラー: 安全保存の検証処理が候補データを返しませんでした"
            )
        candidate.path = result
        self.level = candidate
        self.records = candidate_records
        self.baseline_gvas_roundtrip_identical = True
        self.capture_baseline()
        self.duplicated_pals.clear()
        self.deleted_pals.clear()
        return result


__all__ = [
    "RoundTripReport",
    "SaveSession",
    "SaveVerificationError",
    "ServerRunningError",
    "SessionError",
    "SourceChangedError",
    "semantic_digest",
]
