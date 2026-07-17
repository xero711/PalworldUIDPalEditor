"""Validated, UID-scoped bulk Pal deletion.

An individual Pal is represented by the same InstanceId in three Level.sav
collections: the complete character map entry, one character-container slot,
and one guild character handle.  Deleting only one of those nodes leaves a
broken reference graph, so this module validates and removes all three as one
transaction.

The operation is deliberately scoped to exact InstanceIds owned by one player.
It never deletes by CharacterID and it never writes a player or DPS save.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .duplication import (
    _character_instance_id,
    _container_id,
    _container_slots,
    _entry_raw,
    _group_raw,
    _handle_instance_id,
    _require_list_property,
    _require_mapping,
    _slot_instance_id,
    _slot_raw,
)
from .identifiers import normalize_uid, try_normalize_uid
from .pals import PalRecord, _identifier, _payload, _save_parameter, _world_data
from .properties import json_safe, property_scalar


class PalDeletionError(RuntimeError):
    """Raised when selected Pals cannot be deleted without ambiguity."""


@dataclass(frozen=True, slots=True)
class DeletePalResult:
    """The exact three-reference deletion plan for one Pal."""

    instance_id: str
    character_id: str
    nickname: str
    level: int | None
    location: str
    target_container_id: str
    slot_index: int
    group_id: str
    character_entry_index: int
    character_entry_sha256: str
    container_slot_sha256: str
    group_handle_sha256: str
    record: PalRecord = field(repr=False, compare=False)

    @property
    def container_id(self) -> str:
        return self.target_container_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "character_id": self.character_id,
            "nickname": self.nickname,
            "level": self.level,
            "location": self.location,
            "target_container_id": self.target_container_id,
            "slot_index": self.slot_index,
            "group_id": self.group_id,
            "character_entry_index": self.character_entry_index,
            "character_entry_sha256": self.character_entry_sha256,
            "container_slot_sha256": self.container_slot_sha256,
            "group_handle_sha256": self.group_handle_sha256,
        }


@dataclass(frozen=True, slots=True)
class _PlannedDeletion:
    result: DeletePalResult
    character_entries: list[Any] = field(repr=False, compare=False)
    character_entry: Any = field(repr=False, compare=False)
    container_slots: list[Any] = field(repr=False, compare=False)
    container_slot: Any = field(repr=False, compare=False)
    group_handles: list[Any] = field(repr=False, compare=False)
    group_handle: Any = field(repr=False, compare=False)


def _semantic_digest(value: Any) -> str:
    payload = json.dumps(
        json_safe(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8", "surrogatepass")
    return hashlib.sha256(payload).hexdigest().upper()


def _find_record(
    records: Sequence[PalRecord], target_uid: str, instance_id: str
) -> PalRecord:
    matches = [
        record
        for record in records
        if try_normalize_uid(record.instance_id) == instance_id
    ]
    if len(matches) != 1:
        raise PalDeletionError(
            "削除対象パルが現在の抽出結果内で一意に見つかりません: "
            f"{instance_id}（一致={len(matches)}件）"
        )
    record = matches[0]
    if record.readonly:
        raise PalDeletionError(f"読取専用のパルは削除できません: {instance_id}")
    if try_normalize_uid(record.owner_uid) != target_uid:
        raise PalDeletionError(
            f"削除対象パルの所有者が対象プレイヤーと一致しません: {instance_id}"
        )
    if len(record.character_entry_indexes) != 1:
        raise PalDeletionError(
            f"CharacterSaveParameterMap参照が一意でないため削除できません: {instance_id}"
        )
    if record.reference_warnings:
        raise PalDeletionError(
            f"参照整合性の警告があるパルは削除できません: {instance_id}; "
            + ", ".join(record.reference_warnings)
        )
    return record


def _declared_slot(
    save_parameter: Mapping[str, Any], instance_id: str
) -> tuple[str, int]:
    slot_id = _payload(save_parameter.get("SlotId"))
    slot_id = _require_mapping(slot_id, f"{instance_id}.SaveParameter.SlotId.value")
    container = _payload(slot_id.get("ContainerId"))
    container = _require_mapping(
        container,
        f"{instance_id}.SaveParameter.SlotId.value.ContainerId.value",
    )
    container_id = _identifier(container.get("ID"))
    slot_index = property_scalar(slot_id.get("SlotIndex"))
    if not container_id:
        raise PalDeletionError(
            f"削除対象パルの宣言ContainerIdが見つかりません: {instance_id}"
        )
    if isinstance(slot_index, bool) or not isinstance(slot_index, int) or slot_index < 0:
        raise PalDeletionError(
            f"削除対象パルの宣言SlotIndexが不正です: {instance_id}; {slot_index!r}"
        )
    return container_id, slot_index


def _group_id(entry: Mapping[str, Any], instance_id: str) -> str:
    raw = _entry_raw(entry, f"{instance_id}.CharacterSaveParameterMap")
    group_id = _identifier(raw.get("group_id"))
    if not group_id:
        raise PalDeletionError(
            f"削除対象パルのgroup_idが見つかりません: {instance_id}"
        )
    return group_id


def _group_entry_id(
    entry: Mapping[str, Any], raw: Mapping[str, Any]
) -> str | None:
    return _identifier(entry.get("key")) or _identifier(raw.get("group_id"))


def _identity_sequence_without(items: list[Any], removed: Sequence[Any]) -> list[Any]:
    removed_ids = {id(item) for item in removed}
    return [item for item in items if id(item) not in removed_ids]


def _same_identity_sequence(left: Sequence[Any], right: Sequence[Any]) -> bool:
    return len(left) == len(right) and all(a is b for a, b in zip(left, right))


def pal_reference_counts(
    level_data: Any, instance_ids: Sequence[Any]
) -> dict[str, dict[str, int]]:
    """Count each requested InstanceId in the three canonical collections."""

    requested = tuple(normalize_uid(value) for value in instance_ids)
    requested_set = set(requested)
    counts = {
        value: {"character": 0, "container_slot": 0, "group_handle": 0}
        for value in requested
    }
    if not requested:
        return counts

    world = _world_data(level_data)
    if not isinstance(world, Mapping):
        raise PalDeletionError("worldSaveDataが見つかりません")
    character_entries = _require_list_property(
        world.get("CharacterSaveParameterMap"),
        ".worldSaveData.CharacterSaveParameterMap",
    )
    container_entries = _require_list_property(
        world.get("CharacterContainerSaveData"),
        ".worldSaveData.CharacterContainerSaveData",
    )
    group_entries = _require_list_property(
        world.get("GroupSaveDataMap"),
        ".worldSaveData.GroupSaveDataMap",
    )

    for entry in character_entries:
        if not isinstance(entry, Mapping):
            continue
        instance_id = _character_instance_id(entry)
        if instance_id in requested_set:
            counts[instance_id]["character"] += 1

    for container_index, container in enumerate(container_entries):
        if not isinstance(container, Mapping):
            continue
        _, slots = _container_slots(
            container,
            f".worldSaveData.CharacterContainerSaveData[{container_index}]",
        )
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                continue
            instance_id = _slot_instance_id(
                slot,
                f".worldSaveData.CharacterContainerSaveData[{container_index}]"
                f".value.Slots[{slot_index}]",
            )
            if instance_id in requested_set:
                counts[instance_id]["container_slot"] += 1

    for group_index, group in enumerate(group_entries):
        if not isinstance(group, Mapping):
            continue
        raw = _group_raw(group, f".worldSaveData.GroupSaveDataMap[{group_index}]")
        handles = raw.get("individual_character_handle_ids")
        if not isinstance(handles, list):
            raise PalDeletionError(
                "GroupSaveDataMap.individual_character_handle_idsがリストではありません"
            )
        for handle in handles:
            if not isinstance(handle, Mapping):
                continue
            instance_id = _handle_instance_id(handle)
            if instance_id in requested_set:
                counts[instance_id]["group_handle"] += 1
    return counts


def assert_pal_references_absent(level_data: Any, instance_ids: Sequence[Any]) -> None:
    counts = pal_reference_counts(level_data, instance_ids)
    remaining = {
        instance_id: values
        for instance_id, values in counts.items()
        if any(values.values())
    }
    if remaining:
        raise PalDeletionError(
            "削除済みInstanceIdの参照が残っています: "
            + json.dumps(remaining, ensure_ascii=False, sort_keys=True)
        )


def delete_owned_pals(
    level_data: Any,
    records: Sequence[PalRecord],
    target_uid: Any,
    instance_ids: Sequence[Any],
) -> list[DeletePalResult]:
    """Remove selected owned Pals from all three Level.sav references.

    Every target is completely preflighted before the first mutation.  If a
    postcondition unexpectedly fails, all touched lists are restored to their
    original identity-preserving sequences before the exception escapes.
    """

    target = normalize_uid(target_uid)
    requested = tuple(sorted(normalize_uid(value) for value in instance_ids))
    if not requested:
        raise ValueError("削除対象パルを1体以上指定してください")
    if len(set(requested)) != len(requested):
        raise ValueError("削除対象InstanceIdが重複しています")

    world = _world_data(level_data)
    if not isinstance(world, Mapping):
        raise PalDeletionError("worldSaveDataが見つかりません")
    character_entries = _require_list_property(
        world.get("CharacterSaveParameterMap"),
        ".worldSaveData.CharacterSaveParameterMap",
    )
    container_entries = _require_list_property(
        world.get("CharacterContainerSaveData"),
        ".worldSaveData.CharacterContainerSaveData",
    )
    group_entries = _require_list_property(
        world.get("GroupSaveDataMap"),
        ".worldSaveData.GroupSaveDataMap",
    )

    # Index every physical slot and group handle once.  A target must appear
    # exactly once in each index; stale duplicate references fail closed.
    slots_by_instance: dict[str, list[tuple[str, int, list[Any], Mapping[str, Any]]]] = {}
    for container_index, container in enumerate(container_entries):
        if not isinstance(container, Mapping):
            continue
        container_id = _container_id(container)
        if not container_id:
            raise PalDeletionError(
                "CharacterContainerSaveDataにContainerIdのない項目があります"
            )
        _, slots = _container_slots(
            container,
            f".worldSaveData.CharacterContainerSaveData[{container_index}]",
        )
        for list_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                raise PalDeletionError(
                    f"CharacterContainerSaveData[{container_index}]のslotが不正です"
                )
            instance_id = _slot_instance_id(
                slot,
                f".worldSaveData.CharacterContainerSaveData[{container_index}]"
                f".value.Slots[{list_index}]",
            )
            if instance_id:
                slots_by_instance.setdefault(instance_id, []).append(
                    (container_id, list_index, slots, slot)
                )

    groups_by_id: dict[str, list[tuple[Mapping[str, Any], MutableMapping[str, Any]]]] = {}
    handles_by_instance: dict[
        str, list[tuple[str | None, list[Any], Mapping[str, Any]]]
    ] = {}
    for group_index, group in enumerate(group_entries):
        if not isinstance(group, Mapping):
            continue
        raw = _group_raw(group, f".worldSaveData.GroupSaveDataMap[{group_index}]")
        entry_group_id = _group_entry_id(group, raw)
        if entry_group_id:
            groups_by_id.setdefault(entry_group_id, []).append((group, raw))
        handles = raw.get("individual_character_handle_ids")
        if not isinstance(handles, list):
            raise PalDeletionError(
                "GroupSaveDataMap.individual_character_handle_idsがリストではありません"
            )
        for handle in handles:
            if not isinstance(handle, Mapping):
                raise PalDeletionError("Guildのcharacter handleが不正です")
            instance_id = _handle_instance_id(handle)
            if instance_id:
                handles_by_instance.setdefault(instance_id, []).append(
                    (entry_group_id, handles, handle)
                )

    plans: list[_PlannedDeletion] = []
    for instance_id in requested:
        record = _find_record(records, target, instance_id)
        character_matches = [
            (index, entry)
            for index, entry in enumerate(character_entries)
            if isinstance(entry, Mapping)
            and _character_instance_id(entry) == instance_id
        ]
        if len(character_matches) != 1:
            raise PalDeletionError(
                "削除対象InstanceIdがCharacterSaveParameterMap内で一意ではありません: "
                f"{instance_id}（一致={len(character_matches)}件）"
            )
        character_index, character_entry = character_matches[0]
        save_parameter = _save_parameter(character_entry)
        if not isinstance(save_parameter, Mapping):
            raise PalDeletionError(
                f"削除対象パルのSaveParameterが見つかりません: {instance_id}"
            )
        if _identifier(save_parameter.get("OwnerPlayerUId")) != target:
            raise PalDeletionError(
                f"削除対象パルのOwnerPlayerUIdが対象UIDと一致しません: {instance_id}"
            )

        declared_container_id, declared_slot_index = _declared_slot(
            save_parameter, instance_id
        )
        slot_matches = slots_by_instance.get(instance_id, [])
        if len(slot_matches) != 1:
            raise PalDeletionError(
                "削除対象InstanceIdの物理コンテナslotが一意ではありません: "
                f"{instance_id}（一致={len(slot_matches)}件）"
            )
        actual_container_id, _list_index, slot_parent, slot = slot_matches[0]
        actual_slot_index = property_scalar(slot.get("SlotIndex"))
        if (
            actual_container_id != declared_container_id
            or actual_slot_index != declared_slot_index
        ):
            raise PalDeletionError(
                "削除対象パルのSaveParameter.SlotIdと物理slotが一致しません: "
                f"{instance_id}"
            )
        if record.container_id != declared_container_id or record.slot_index != declared_slot_index:
            raise PalDeletionError(
                f"削除対象パルの抽出済み配置情報が物理slotと一致しません: {instance_id}"
            )

        group_id = _group_id(character_entry, instance_id)
        group_matches = groups_by_id.get(group_id, [])
        if len(group_matches) != 1:
            raise PalDeletionError(
                f"削除対象パルの所属guildが一意ではありません: {instance_id}"
            )
        group_entry, group_raw = group_matches[0]
        group_value = _require_mapping(
            group_entry.get("value"), f"{instance_id}.GroupSaveDataMap.value"
        )
        group_type = property_scalar(
            group_value.get("GroupType"), group_raw.get("group_type")
        )
        if str(group_type or "") != "EPalGroupType::Guild":
            raise PalDeletionError(
                f"削除対象パルの所属groupがGuildではありません: {instance_id}"
            )
        handle_matches = handles_by_instance.get(instance_id, [])
        if len(handle_matches) != 1 or handle_matches[0][0] != group_id:
            raise PalDeletionError(
                "削除対象InstanceIdのguild handleが所属guild内で一意ではありません: "
                f"{instance_id}（一致={len(handle_matches)}件）"
            )
        _handle_group_id, handle_parent, handle = handle_matches[0]

        key = _require_mapping(
            character_entry.get("key"), f"{instance_id}.CharacterSaveParameterMap.key"
        )
        slot_raw = _slot_raw(slot, f"{instance_id}.CharacterContainerSaveData.slot")
        entry_identity = _identifier(key.get("PlayerUId"))
        slot_identity = _identifier(
            slot_raw.get("player_uid", slot_raw.get("PlayerUId"))
        )
        handle_identity = _identifier(handle.get("guid"))
        if (
            entry_identity is None
            or slot_identity is None
            or handle_identity is None
            or len({entry_identity, slot_identity, handle_identity}) != 1
        ):
            raise PalDeletionError(
                f"削除対象パルの複合handle識別子が3参照で一致しません: {instance_id}"
            )

        result = DeletePalResult(
            instance_id=instance_id,
            character_id=record.character_id,
            nickname=record.nickname,
            level=record.level,
            location=record.location,
            target_container_id=declared_container_id,
            slot_index=declared_slot_index,
            group_id=group_id,
            character_entry_index=character_index,
            character_entry_sha256=_semantic_digest(character_entry),
            container_slot_sha256=_semantic_digest(slot),
            group_handle_sha256=_semantic_digest(handle),
            record=record,
        )
        plans.append(
            _PlannedDeletion(
                result=result,
                character_entries=character_entries,
                character_entry=character_entry,
                container_slots=slot_parent,
                container_slot=slot,
                group_handles=handle_parent,
                group_handle=handle,
            )
        )

    # Snapshot each touched list by identity.  Slice restoration is lossless
    # because deletion never mutates a retained node.
    touched: dict[int, tuple[list[Any], list[Any], list[Any]]] = {}
    for plan in plans:
        for parent, node in (
            (plan.character_entries, plan.character_entry),
            (plan.container_slots, plan.container_slot),
            (plan.group_handles, plan.group_handle),
        ):
            marker = id(parent)
            if marker not in touched:
                touched[marker] = (parent, list(parent), [])
            touched[marker][2].append(node)

    try:
        for parent, before, removed in touched.values():
            expected = _identity_sequence_without(before, removed)
            parent[:] = expected
            if not _same_identity_sequence(parent, expected):
                raise PalDeletionError("削除対象以外の配列要素が変化しました")

        assert_pal_references_absent(level_data, requested)
        return [plan.result for plan in plans]
    except Exception as exc:
        for parent, before, _removed in touched.values():
            parent[:] = before
        if isinstance(exc, PalDeletionError):
            raise
        raise PalDeletionError(
            "パルの一括削除検証に失敗したため、全件を取り消しました"
        ) from exc


__all__ = [
    "DeletePalResult",
    "PalDeletionError",
    "assert_pal_references_absent",
    "delete_owned_pals",
    "pal_reference_counts",
]
