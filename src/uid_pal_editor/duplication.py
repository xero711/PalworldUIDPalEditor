"""Safe Pal duplication for Palworld 1.0 world saves.

A Pal character is referenced by the same composite character handle in three
places in ``Level.sav``:

* ``CharacterSaveParameterMap`` (the complete character record),
* ``CharacterContainerSaveData`` (one occupied container slot), and
* ``GroupSaveDataMap`` (one guild character handle).

This module deliberately treats those references as one transaction.  It
copies the source nodes losslessly, changes only the new instance ID and the
target PalBox slot, validates the resulting graph, and rolls all three appends
back if validation fails.  The handle's ``PlayerUId``/``player_uid``/``guid``
component is *not* the owner UID and is therefore preserved from the source.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .identifiers import ZERO_UID, normalize_uid, try_normalize_uid
from .pals import (
    PalRecord,
    _character_instance_id,
    _identifier,
    _payload,
    _save_data,
    _save_parameter,
    _world_data,
    extract_owned_pals,
    get_player_container_ids,
    property_scalar,
)


class PalDuplicationError(RuntimeError):
    """Raised when a Pal cannot be duplicated without risking save integrity."""


class PalBoxFullError(PalDuplicationError):
    """Raised when the target player's PalBox has no free declared slot."""


def pal_box_free_slot_count(level_gvas: Any, player_gvas: Any) -> int:
    """Return the exact number of unoccupied declared PalBox slots.

    This read-only preflight uses SlotNum and every stored SlotIndex rather
    than the extracted owned-Pal list, so unrelated/corrupt occupants cannot
    accidentally make the GUI promise space that does not exist.
    """

    if player_gvas is None:
        raise PalDuplicationError("対象プレイヤーセーブが見つかりません")
    pal_box_id = get_player_container_ids(player_gvas).pal_box_container_id
    if not pal_box_id or pal_box_id == ZERO_UID:
        raise PalDuplicationError(
            "対象プレイヤーのPalStorageContainerIdが見つかりません"
        )
    world = _world_data(level_gvas)
    if not isinstance(world, Mapping):
        raise PalDuplicationError("worldSaveDataが見つかりません")
    container_entries = _require_list_property(
        world.get("CharacterContainerSaveData"),
        ".worldSaveData.CharacterContainerSaveData",
    )
    box_matches = [
        entry
        for entry in container_entries
        if isinstance(entry, Mapping) and _container_id(entry) == pal_box_id
    ]
    if len(box_matches) != 1:
        raise PalDuplicationError(
            "対象パルボックスがCharacterContainerSaveData内で一意に見つかりません"
        )
    box_value, box_slots = _container_slots(
        box_matches[0],
        ".worldSaveData.CharacterContainerSaveData[対象パルボックス]",
    )
    capacity = property_scalar(box_value.get("SlotNum"))
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
        raise PalDuplicationError("対象パルボックスのSlotNumが不正です")
    used_slots: set[int] = set()
    for index, slot in enumerate(box_slots):
        if not isinstance(slot, Mapping):
            raise PalDuplicationError(f"対象パルボックスのスロット{index}が不正です")
        slot_index = property_scalar(slot.get("SlotIndex"))
        if (
            isinstance(slot_index, bool)
            or not isinstance(slot_index, int)
            or not 0 <= slot_index < capacity
        ):
            raise PalDuplicationError(
                f"対象パルボックスに不正なSlotIndexがあります: {slot_index!r}"
            )
        if slot_index in used_slots:
            raise PalDuplicationError(
                f"対象パルボックスに重複したSlotIndexがあります: {slot_index}"
            )
        used_slots.add(slot_index)
    return capacity - len(used_slots)


@dataclass(frozen=True, slots=True)
class DuplicatePalResult:
    """Identity and destination of one successfully duplicated Pal."""

    source_instance_id: str
    new_instance_id: str
    target_container_id: str
    slot_index: int
    group_id: str
    record: PalRecord = field(repr=False, compare=False)

    @property
    def container_id(self) -> str:
        """Compatibility alias for callers displaying the destination."""

        return self.target_container_id


def _require_mapping(value: Any, path: str) -> MutableMapping[str, Any]:
    if not isinstance(value, MutableMapping):
        raise PalDuplicationError(f"{path}が存在しないか、変更可能な構造ではありません")
    return value


def _require_list_property(value: Any, path: str) -> list[Any]:
    """Return the actual mutable list held by an Array/Map property."""

    if isinstance(value, MutableMapping) and "value" in value:
        value = value["value"]
    if isinstance(value, list):
        return value
    if isinstance(value, MutableMapping):
        values = value.get("values")
        if isinstance(values, list):
            return values
    raise PalDuplicationError(f"{path}が存在しないか、変更可能なリストではありません")


def _entry_raw(entry: Mapping[str, Any], path: str) -> MutableMapping[str, Any]:
    value = _require_mapping(entry.get("value"), f"{path}.value")
    raw = _payload(value.get("RawData"))
    return _require_mapping(raw, f"{path}.value.RawData.value")


def _slot_raw(slot: Mapping[str, Any], path: str) -> MutableMapping[str, Any]:
    raw = _payload(slot.get("RawData"))
    return _require_mapping(raw, f"{path}.RawData.value")


def _group_raw(entry: Mapping[str, Any], path: str) -> MutableMapping[str, Any]:
    value = _require_mapping(entry.get("value"), f"{path}.value")
    raw = _payload(value.get("RawData"))
    return _require_mapping(raw, f"{path}.value.RawData.value")


def _property_value(
    property_node: Any, path: str
) -> tuple[MutableMapping[str, Any], Any]:
    node = _require_mapping(property_node, path)
    if "value" not in node:
        raise PalDuplicationError(f"{path}.valueが存在しません")
    return node, node["value"]


def _coerce_guid_like(template: Any, normalized: str, path: str) -> Any:
    """Create a GUID value using the decoded source value's representation."""

    canonical = str(uuid.UUID(hex=normalized))
    if isinstance(template, uuid.UUID):
        return uuid.UUID(hex=normalized)

    from_str = getattr(type(template), "from_str", None)
    if callable(from_str):
        try:
            return from_str(canonical)
        except Exception as exc:  # pragma: no cover - defensive third-party type
            raise PalDuplicationError(
                f"{path}のGUID表現を作成できませんでした"
            ) from exc

    if isinstance(template, str):
        original = template.strip()
        prefix = "UID" if original[:3].casefold() == "uid" else ""
        body = original[3:] if prefix else original
        braced = body.startswith("{") and body.endswith("}")
        if braced:
            body = body[1:-1]
        rendered = canonical if "-" in body else normalized
        if body.islower():
            rendered = rendered.lower()
        if braced:
            rendered = "{" + rendered + "}"
        return prefix + rendered

    raise PalDuplicationError(f"{path}のGUID表現には対応していません")


def _set_property_guid(property_node: Any, normalized: str, path: str) -> None:
    node, old_value = _property_value(property_node, path)
    node["value"] = _coerce_guid_like(old_value, normalized, f"{path}.value")


def _set_property_int(property_node: Any, value: int, path: str) -> None:
    node, old_value = _property_value(property_node, path)
    if isinstance(old_value, bool) or not isinstance(old_value, int):
        raise PalDuplicationError(f"{path}.valueが整数ではありません")
    node["value"] = value


def _container_id(entry: Mapping[str, Any]) -> str | None:
    key = entry.get("key")
    if isinstance(key, Mapping):
        return _identifier(key.get("ID"))
    return _identifier(key)


def _container_slots(
    entry: Mapping[str, Any], path: str
) -> tuple[MutableMapping[str, Any], list[Any]]:
    value = _require_mapping(entry.get("value"), f"{path}.value")
    slots = _require_list_property(value.get("Slots"), f"{path}.value.Slots")
    return value, slots


def _slot_instance_id(slot: Mapping[str, Any], path: str) -> str | None:
    raw = _slot_raw(slot, path)
    return _identifier(raw.get("instance_id", raw.get("InstanceId")))


def _handle_instance_id(handle: Mapping[str, Any]) -> str | None:
    return _identifier(handle.get("instance_id", handle.get("InstanceId")))


def _remove_identity(items: list[Any], value: Any) -> None:
    for index in range(len(items) - 1, -1, -1):
        if items[index] is value:
            del items[index]
            return


def _find_source_record(
    records: Sequence[PalRecord], target_uid: str, source_instance_id: str
) -> PalRecord:
    matches = [
        record
        for record in records
        if try_normalize_uid(record.instance_id) == source_instance_id
    ]
    if len(matches) != 1:
        raise PalDuplicationError(
            "コピー元パルが現在の抽出結果内で一意に見つかりません"
        )
    source = matches[0]
    if source.readonly:
        raise PalDuplicationError("読取専用または所有者推定のパルはコピーできません")
    if try_normalize_uid(source.owner_uid) != target_uid:
        raise PalDuplicationError(
            "コピー元パルの所有者が対象プレイヤーと一致しません"
        )
    return source


def _new_instance_id(
    factory: Callable[[], Any], occupied: set[str]
) -> str:
    try:
        generated = normalize_uid(factory())
    except Exception as exc:
        raise PalDuplicationError("新しいパルインスタンスIDを生成できませんでした") from exc
    if generated == ZERO_UID:
        raise PalDuplicationError("新しいパルインスタンスIDにゼロGUIDは使用できません")
    if generated in occupied:
        raise PalDuplicationError("生成したパルインスタンスIDはすでに使用されています")
    return generated


def duplicate_owned_pal(
    level_gvas: Any,
    player_gvas: Any,
    records: Sequence[PalRecord],
    target_uid: Any,
    source_instance_id: Any,
    *,
    uuid_factory: Callable[[], Any] = uuid.uuid4,
) -> DuplicatePalResult:
    """Duplicate one exactly-owned Pal into the target player's PalBox.

    All structural checks and all deep copies happen before mutation.  The
    three list appends are then treated transactionally and are rolled back on
    any exception or postcondition failure.
    """

    target = normalize_uid(target_uid)
    source_id = normalize_uid(source_instance_id)
    source_record = _find_source_record(records, target, source_id)

    player_data = _save_data(player_gvas)
    player_ids = {_identifier(player_data.get("PlayerUId"))}
    individual_id = _payload(player_data.get("IndividualId"))
    if isinstance(individual_id, Mapping):
        player_ids.add(_identifier(individual_id.get("PlayerUId")))
    player_ids.discard(None)
    if not player_ids or player_ids != {target}:
        raise PalDuplicationError(
            "読み込んだプレイヤーセーブのUIDが対象UIDと一致しません"
        )
    pal_box_id = get_player_container_ids(player_gvas).pal_box_container_id
    if not pal_box_id or pal_box_id == ZERO_UID:
        raise PalDuplicationError(
            "対象プレイヤーのPalStorageContainerIdが見つかりません"
        )

    world = _world_data(level_gvas)
    if not isinstance(world, Mapping):
        raise PalDuplicationError("worldSaveDataが見つかりません")
    character_entries = _require_list_property(
        world.get("CharacterSaveParameterMap"),
        ".worldSaveData.CharacterSaveParameterMap",
    )
    container_entries = _require_list_property(
        world.get("CharacterContainerSaveData"),
        ".worldSaveData.CharacterContainerSaveData",
    )
    group_entries = _require_list_property(
        world.get("GroupSaveDataMap"), ".worldSaveData.GroupSaveDataMap"
    )

    source_entries = [
        entry
        for entry in character_entries
        if isinstance(entry, Mapping) and _character_instance_id(entry) == source_id
    ]
    if len(source_entries) != 1:
        raise PalDuplicationError(
            "コピー元InstanceIdがCharacterSaveParameterMap内で一意ではありません"
        )
    source_entry = source_entries[0]
    source_parameter = _save_parameter(source_entry)
    if not isinstance(source_parameter, Mapping):
        raise PalDuplicationError("コピー元のSaveParameterが見つかりません")
    if _identifier(source_parameter.get("OwnerPlayerUId")) != target:
        raise PalDuplicationError(
            "コピー元のOwnerPlayerUIdが対象UIDと一致しません"
        )

    box_matches = [
        entry
        for entry in container_entries
        if isinstance(entry, Mapping) and _container_id(entry) == pal_box_id
    ]
    if len(box_matches) != 1:
        raise PalDuplicationError(
            "対象パルボックスがCharacterContainerSaveData内で一意に見つかりません"
        )
    box_entry = box_matches[0]
    box_value, box_slots = _container_slots(
        box_entry, ".worldSaveData.CharacterContainerSaveData[対象パルボックス]"
    )
    capacity = property_scalar(box_value.get("SlotNum"))
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
        raise PalDuplicationError("対象パルボックスのSlotNumが不正です")

    used_slots: set[int] = set()
    for index, slot in enumerate(box_slots):
        if not isinstance(slot, Mapping):
            raise PalDuplicationError(f"対象パルボックスのスロット{index}が不正です")
        slot_index = property_scalar(slot.get("SlotIndex"))
        if (
            isinstance(slot_index, bool)
            or not isinstance(slot_index, int)
            or not 0 <= slot_index < capacity
        ):
            raise PalDuplicationError(
                f"対象パルボックスに不正なSlotIndexがあります: {slot_index!r}"
            )
        if slot_index in used_slots:
            raise PalDuplicationError(
                f"対象パルボックスに重複したSlotIndexがあります: {slot_index}"
            )
        used_slots.add(slot_index)
    try:
        free_slot = next(index for index in range(capacity) if index not in used_slots)
    except StopIteration as exc:
        raise PalBoxFullError("対象プレイヤーのパルボックスに空きがありません") from exc

    source_slot_matches: list[tuple[str, Mapping[str, Any]]] = []
    occupied_ids: set[str] = {
        identifier
        for entry in character_entries
        if isinstance(entry, Mapping)
        for identifier in (_character_instance_id(entry),)
        if identifier is not None
    }
    for container_index, container in enumerate(container_entries):
        if not isinstance(container, Mapping):
            continue
        container_id = _container_id(container)
        _, slots = _container_slots(
            container,
            f".worldSaveData.CharacterContainerSaveData[{container_index}]",
        )
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                continue
            path = (
                f".worldSaveData.CharacterContainerSaveData[{container_index}]"
                f".value.Slots[{slot_index}]"
            )
            instance_id = _slot_instance_id(slot, path)
            if instance_id:
                occupied_ids.add(instance_id)
            if instance_id == source_id:
                source_slot_matches.append((container_id or "", slot))
    if len(source_slot_matches) != 1:
        raise PalDuplicationError(
            "コピー元InstanceIdがCharacterContainerSaveData内で一意ではありません"
        )
    source_container_id, source_slot = source_slot_matches[0]

    declared_slot = _payload(source_parameter.get("SlotId"))
    declared_slot = _require_mapping(
        declared_slot, "コピー元SaveParameter.SlotId.value"
    )
    declared_container = _payload(declared_slot.get("ContainerId"))
    declared_container = _require_mapping(
        declared_container, "コピー元SaveParameter.SlotId.value.ContainerId.value"
    )
    declared_container_id = _identifier(declared_container.get("ID"))
    declared_slot_index = property_scalar(declared_slot.get("SlotIndex"))
    actual_slot_index = property_scalar(source_slot.get("SlotIndex"))
    if (
        declared_container_id != source_container_id
        or declared_slot_index != actual_slot_index
    ):
        raise PalDuplicationError(
            "コピー元のSaveParameter.SlotIdとCharacterContainerSaveDataが一致しません"
        )

    source_raw = _entry_raw(
        source_entry, "コピー元CharacterSaveParameterMap項目"
    )
    group_id = _identifier(source_raw.get("group_id"))
    if not group_id or group_id == ZERO_UID:
        raise PalDuplicationError("コピー元パルのgroup_idが見つかりません")

    matching_groups: list[tuple[Mapping[str, Any], MutableMapping[str, Any]]] = []
    source_handle_matches: list[
        tuple[MutableMapping[str, Any], Mapping[str, Any]]
    ] = []
    for group_index, group_entry in enumerate(group_entries):
        if not isinstance(group_entry, Mapping):
            continue
        raw = _group_raw(
            group_entry, f".worldSaveData.GroupSaveDataMap[{group_index}]"
        )
        entry_group_id = _identifier(group_entry.get("key")) or _identifier(
            raw.get("group_id")
        )
        if entry_group_id == group_id:
            matching_groups.append((group_entry, raw))
        handles = raw.get("individual_character_handle_ids", [])
        if not isinstance(handles, list):
            raise PalDuplicationError(
                "グループのindividual_character_handle_idsが変更可能なリストではありません"
            )
        for handle in handles:
            if not isinstance(handle, Mapping):
                continue
            instance_id = _handle_instance_id(handle)
            if instance_id:
                occupied_ids.add(instance_id)
            if instance_id == source_id:
                source_handle_matches.append((raw, handle))
    if len(matching_groups) != 1:
        raise PalDuplicationError(
            "コピー元group_idに対応するGroupSaveDataMap項目が一意ではありません"
        )
    group_entry, group_raw = matching_groups[0]
    group_value = _require_mapping(
        group_entry.get("value"), "コピー元GroupSaveDataMap項目.value"
    )
    group_type = property_scalar(
        group_value.get("GroupType"), group_raw.get("group_type")
    )
    if str(group_type or "") != "EPalGroupType::Guild":
        raise PalDuplicationError(
            "コピー元パルの所属グループがギルドではないため、安全にコピーできません"
        )
    guild_member_uids = {
        _identifier(player.get("player_uid", player.get("PlayerUId")))
        for player in group_raw.get("players", [])
        if isinstance(player, Mapping)
    }
    guild_member_uids.discard(None)
    admin_uid = _identifier(group_raw.get("admin_player_uid"))
    if target not in guild_member_uids and admin_uid != target:
        raise PalDuplicationError(
            "対象プレイヤーがコピー元パルの所属ギルドに見つかりません"
        )
    if len(source_handle_matches) != 1 or source_handle_matches[0][0] is not group_raw:
        raise PalDuplicationError(
            "コピー元InstanceIdが所属グループのハンドル一覧内で一意ではありません"
        )
    source_handle = source_handle_matches[0][1]
    group_handles = group_raw.get("individual_character_handle_ids")
    if not isinstance(group_handles, list):  # guarded above, keeps type checkers honest
        raise PalDuplicationError("コピー元グループのハンドル一覧を変更できません")

    source_key = _require_mapping(source_entry.get("key"), "コピー元項目.key")
    entry_identity = _identifier(source_key.get("PlayerUId"))
    source_slot_raw = _slot_raw(source_slot, "コピー元コンテナスロット")
    slot_identity = _identifier(
        source_slot_raw.get("player_uid", source_slot_raw.get("PlayerUId"))
    )
    handle_identity = _identifier(source_handle.get("guid"))
    if (
        entry_identity is None
        or slot_identity is None
        or handle_identity is None
        or len({entry_identity, slot_identity, handle_identity}) != 1
    ):
        raise PalDuplicationError(
            "コピー元の複合ハンドル識別子が3つの参照先で一致しません"
        )

    new_id = _new_instance_id(uuid_factory, occupied_ids)

    try:
        cloned_entry = copy.deepcopy(source_entry)
        cloned_slot = copy.deepcopy(source_slot)
        cloned_handle = copy.deepcopy(source_handle)
    except Exception as exc:
        raise PalDuplicationError("コピー元パルをデータ保持したまま複製できませんでした") from exc

    cloned_key = _require_mapping(cloned_entry.get("key"), "複製項目.key")
    _set_property_guid(
        cloned_key.get("InstanceId"), new_id, "複製項目.key.InstanceId"
    )
    cloned_parameter = _save_parameter(cloned_entry)
    cloned_parameter = _require_mapping(cloned_parameter, "複製SaveParameter")
    cloned_slot_id = _payload(cloned_parameter.get("SlotId"))
    cloned_slot_id = _require_mapping(
        cloned_slot_id, "複製SaveParameter.SlotId.value"
    )
    cloned_container = _payload(cloned_slot_id.get("ContainerId"))
    cloned_container = _require_mapping(
        cloned_container, "複製SaveParameter.SlotId.value.ContainerId.value"
    )
    _set_property_guid(
        cloned_container.get("ID"),
        pal_box_id,
        "複製SaveParameter.SlotId.value.ContainerId.value.ID",
    )
    _set_property_int(
        cloned_slot_id.get("SlotIndex"),
        free_slot,
        "複製SaveParameter.SlotId.value.SlotIndex",
    )

    _set_property_int(
        cloned_slot.get("SlotIndex"), free_slot, "複製コンテナスロット.SlotIndex"
    )
    cloned_slot_raw = _slot_raw(cloned_slot, "複製コンテナスロット")
    cloned_slot_instance_key = (
        "instance_id" if "instance_id" in cloned_slot_raw else "InstanceId"
    )
    if cloned_slot_instance_key not in cloned_slot_raw:
        raise PalDuplicationError("複製したコンテナスロットにinstance_idがありません")
    cloned_slot_raw[cloned_slot_instance_key] = _coerce_guid_like(
        cloned_slot_raw[cloned_slot_instance_key],
        new_id,
        f"複製コンテナスロット.RawData.{cloned_slot_instance_key}",
    )

    cloned_handle_key = (
        "instance_id" if "instance_id" in cloned_handle else "InstanceId"
    )
    if cloned_handle_key not in cloned_handle:
        raise PalDuplicationError("複製したグループハンドルにinstance_idがありません")
    cloned_handle[cloned_handle_key] = _coerce_guid_like(
        cloned_handle[cloned_handle_key],
        new_id,
        f"複製ギルドハンドル.{cloned_handle_key}",
    )

    inserted: list[tuple[list[Any], Any]] = []
    try:
        character_entries.append(cloned_entry)
        inserted.append((character_entries, cloned_entry))
        box_slots.append(cloned_slot)
        inserted.append((box_slots, cloned_slot))
        group_handles.append(cloned_handle)
        inserted.append((group_handles, cloned_handle))

        new_character_matches = [
            entry
            for entry in character_entries
            if isinstance(entry, Mapping) and _character_instance_id(entry) == new_id
        ]
        new_slot_matches: list[tuple[str | None, Mapping[str, Any]]] = []
        for container_index, container in enumerate(container_entries):
            if not isinstance(container, Mapping):
                continue
            container_id = _container_id(container)
            _, slots = _container_slots(
                container,
                f".worldSaveData.CharacterContainerSaveData[{container_index}]",
            )
            for slot_index, slot in enumerate(slots):
                if isinstance(slot, Mapping) and _slot_instance_id(
                    slot,
                    f".worldSaveData.CharacterContainerSaveData[{container_index}]"
                    f".value.Slots[{slot_index}]",
                ) == new_id:
                    new_slot_matches.append((container_id, slot))
        new_handle_matches = [
            handle
            for entry in group_entries
            if isinstance(entry, Mapping)
            for raw in (_group_raw(entry, "事後検証グループ"),)
            for handle in raw.get("individual_character_handle_ids", [])
            if isinstance(handle, Mapping) and _handle_instance_id(handle) == new_id
        ]
        if (
            len(new_character_matches) != 1
            or len(new_slot_matches) != 1
            or len(new_handle_matches) != 1
            or new_character_matches[0] is not cloned_entry
            or new_slot_matches[0][0] != pal_box_id
            or new_slot_matches[0][1] is not cloned_slot
            or new_handle_matches[0] is not cloned_handle
        ):
            raise PalDuplicationError(
                "事後検証で新しいInstanceIdの参照関係に不整合が見つかりました"
            )

        cloned_entry_identity = _identifier(cloned_key.get("PlayerUId"))
        cloned_slot_identity = _identifier(
            cloned_slot_raw.get("player_uid", cloned_slot_raw.get("PlayerUId"))
        )
        cloned_handle_identity = _identifier(cloned_handle.get("guid"))
        if {
            cloned_entry_identity,
            cloned_slot_identity,
            cloned_handle_identity,
        } != {entry_identity}:
            raise PalDuplicationError(
                "事後検証で複合ハンドル識別子の意図しない変更が見つかりました"
            )

        refreshed = extract_owned_pals(level_gvas, player_gvas, target)
        new_records = [record for record in refreshed if record.instance_id == new_id]
        if len(new_records) != 1:
            raise PalDuplicationError(
                "複製したパルを追加後に一意に検出できませんでした"
            )
        new_record = new_records[0]
        if (
            new_record.readonly
            or new_record.owner_uid != target
            or new_record.location != "PalBox"
            or new_record.container_id != pal_box_id
            or new_record.slot_index != free_slot
        ):
            raise PalDuplicationError(
                "複製したパルの所有者またはパルボックス配置の事後検証に失敗しました"
            )
    except Exception as exc:
        for items, value in reversed(inserted):
            _remove_identity(items, value)
        if isinstance(exc, PalDuplicationError):
            raise
        raise PalDuplicationError(
            "パルのコピーに失敗したため、追加したすべての参照を取り消しました"
        ) from exc

    return DuplicatePalResult(
        source_instance_id=source_id,
        new_instance_id=new_id,
        target_container_id=pal_box_id,
        slot_index=free_slot,
        group_id=group_id,
        record=new_record,
    )


__all__ = [
    "DuplicatePalResult",
    "PalBoxFullError",
    "PalDuplicationError",
    "duplicate_owned_pal",
    "pal_box_free_slot_count",
]
