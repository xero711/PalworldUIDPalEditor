"""Read-only ownership and location indexing for decoded Palworld saves.

The functions in this module retain references to the original decoded
``CharacterSaveParameterMap`` entries, but never mutate them.  This makes the
same records usable by the CLI, GUI, JSON exporter, and a later validated edit
layer without copying or silently reshaping unknown GVAS properties.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .identifiers import ZERO_UID, normalize_uid, try_normalize_uid, uid_matches
from .properties import get_work_suitability as _stored_work_suitability


PalLocation = Literal["Party", "PalBox", "BaseWorker", "Other", "Unslotted"]
OwnershipConfidence = Literal["high", "medium", "low"]


@dataclass(frozen=True, slots=True)
class PlayerContainerIds:
    """Character container IDs stored in a player's ``.sav`` file."""

    party_container_id: str | None = None
    pal_box_container_id: str | None = None

    @property
    def party(self) -> str | None:
        return self.party_container_id

    @property
    def pal_box(self) -> str | None:
        return self.pal_box_container_id


@dataclass(frozen=True, slots=True)
class ContainerSlotRef:
    """One CharacterContainer slot referencing a character instance."""

    instance_id: str
    container_id: str
    slot_index: int | None
    player_uid: str | None = None
    source_path: str = ""


@dataclass(frozen=True, slots=True)
class BaseWorkerContainer:
    """A worker container associated with the target player's guild."""

    container_id: str
    base_camp_id: str | None
    guild_id: str
    source_path: str


@dataclass(slots=True)
class PalRecord:
    """A target-owned or explicitly inferred Pal candidate.

    ``readonly`` is mandatory for inferred guild/base matches.  Callers must
    re-check it before applying imported JSON, even if the GUI already disables
    editing controls.
    """

    pal_instance_id: str
    instance_id: str
    owner_uid: str | None
    location: PalLocation
    container_id: str | None
    slot_index: int | None
    match_reason: str
    confidence: OwnershipConfidence
    readonly: bool
    entry_index: int
    source_path: str
    character_id: str = ""
    nickname: str = ""
    level: int | None = None
    passive_skills: tuple[str, ...] = ()
    active_skills: tuple[str, ...] = ()
    work_suitability_added_ranks: Mapping[str, int] = field(default_factory=dict)
    hp_iv: int | None = None
    attack_iv: int | None = None
    defense_iv: int | None = None
    awakening: bool = False
    friendship_points: int | None = None
    favorite_index: int | None = None
    is_rare_pal: bool = False
    is_imported_character: bool = False
    old_owner_uids: tuple[str, ...] = ()
    guild_id: str | None = None
    base_camp_id: str | None = None
    container_refs: tuple[ContainerSlotRef, ...] = ()
    character_entry_indexes: tuple[int, ...] = ()
    reference_warnings: tuple[str, ...] = ()
    entry: Mapping[str, Any] = field(default_factory=dict, repr=False)
    save_parameter: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @property
    def read_only(self) -> bool:
        """Spelling alias used by some GUI code."""

        return self.readonly

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe identity and summary (excluding raw save nodes)."""

        return {
            "pal_instance_id": self.pal_instance_id,
            "instance_id": self.instance_id,
            "owner_uid": self.owner_uid,
            "location": self.location,
            "container_id": self.container_id,
            "slot_index": self.slot_index,
            "match_reason": self.match_reason,
            "confidence": self.confidence,
            "readonly": self.readonly,
            "source_path": self.source_path,
            "character_id": self.character_id,
            "nickname": self.nickname,
            "level": self.level,
            "passive_skills": list(self.passive_skills),
            "active_skills": list(self.active_skills),
            "work_suitability_added_ranks": dict(
                self.work_suitability_added_ranks
            ),
            "hp_iv": self.hp_iv,
            "attack_iv": self.attack_iv,
            "defense_iv": self.defense_iv,
            "awakening": self.awakening,
            "friendship_points": self.friendship_points,
            "favorite_index": self.favorite_index,
            "is_rare_pal": self.is_rare_pal,
            "is_imported_character": self.is_imported_character,
            "old_owner_uids": list(self.old_owner_uids),
            "guild_id": self.guild_id,
            "base_camp_id": self.base_camp_id,
            "character_entry_indexes": list(self.character_entry_indexes),
            "reference_warnings": list(self.reference_warnings),
        }


def _payload(value: Any) -> Any:
    if isinstance(value, Mapping) and "value" in value:
        return value["value"]
    return value


def property_scalar(value: Any, default: Any = None) -> Any:
    """Extract a scalar from one GVAS property and its Enum/Byte envelope."""

    if value is None:
        return default
    value = _payload(value)
    if isinstance(value, Mapping) and "type" in value and "value" in value:
        value = value["value"]
    return default if value is None else value


def _array_values(value: Any) -> list[Any]:
    value = _payload(value)
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        values = value.get("values", [])
        return values if isinstance(values, list) else list(values or ())
    return []


def _identifier(value: Any) -> str | None:
    value = property_scalar(value)
    normalized = try_normalize_uid(value)
    return normalized


def _nonzero_identifier(value: Any) -> str | None:
    normalized = _identifier(value)
    return normalized if normalized and normalized != ZERO_UID else None


def _properties(data: Any) -> Mapping[str, Any]:
    properties = getattr(data, "properties", None)
    if isinstance(properties, Mapping):
        return properties
    if isinstance(data, Mapping):
        nested = data.get("properties")
        if isinstance(nested, Mapping):
            return nested
        return data
    return {}


def _world_data(data: Any) -> Mapping[str, Any]:
    properties = _properties(data)
    world = properties.get("worldSaveData")
    if world is not None:
        world = _payload(world)
        return world if isinstance(world, Mapping) else {}
    return properties


def _save_data(data: Any) -> Mapping[str, Any]:
    properties = _properties(data)
    save_data = properties.get("SaveData")
    if save_data is not None:
        save_data = _payload(save_data)
        return save_data if isinstance(save_data, Mapping) else {}
    return properties


def _nested_container_id(save_data: Mapping[str, Any], field_name: str) -> str | None:
    container = _payload(save_data.get(field_name, {}))
    if not isinstance(container, Mapping):
        return None
    return _identifier(container.get("ID"))


def get_player_container_ids(player_save: Any) -> PlayerContainerIds:
    """Read Party and PalBox container IDs from a decoded player save."""

    save_data = _save_data(player_save)
    return PlayerContainerIds(
        party_container_id=_nested_container_id(
            save_data, "OtomoCharacterContainerId"
        ),
        pal_box_container_id=_nested_container_id(
            save_data, "PalStorageContainerId"
        ),
    )


def _container_id(entry: Mapping[str, Any]) -> str | None:
    key = entry.get("key")
    if isinstance(key, Mapping):
        identifier = _identifier(key.get("ID"))
        if identifier:
            return identifier
    return _identifier(key)


def index_character_container_slots(
    level_data: Any,
) -> dict[str, tuple[ContainerSlotRef, ...]]:
    """Build a lossless InstanceId -> container/slot reference index."""

    world = _world_data(level_data)
    entries = _array_values(world.get("CharacterContainerSaveData", {}))
    mutable: dict[str, list[ContainerSlotRef]] = {}

    for container_index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            continue
        container_id = _container_id(entry)
        if not container_id:
            continue
        value = entry.get("value", {})
        if not isinstance(value, Mapping):
            continue
        slots = _array_values(value.get("Slots", {}))
        for slot_list_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                continue
            raw = _payload(slot.get("RawData", {}))
            if not isinstance(raw, Mapping):
                continue
            instance_id = _identifier(
                raw.get("instance_id", raw.get("InstanceId"))
            )
            if not instance_id:
                continue
            raw_index = property_scalar(slot.get("SlotIndex"))
            slot_index = (
                int(raw_index)
                if isinstance(raw_index, int) and not isinstance(raw_index, bool)
                else None
            )
            player_uid = _nonzero_identifier(
                raw.get("player_uid", raw.get("PlayerUId"))
            )
            mutable.setdefault(instance_id, []).append(
                ContainerSlotRef(
                    instance_id=instance_id,
                    container_id=container_id,
                    slot_index=slot_index,
                    player_uid=player_uid,
                    source_path=(
                        ".worldSaveData.CharacterContainerSaveData.value"
                        f"[{container_index}].value.Slots.value.values"
                        f"[{slot_list_index}]"
                    ),
                )
            )

    return {key: tuple(refs) for key, refs in mutable.items()}


# A descriptive alias for consumers which prefer a "build" verb.
build_character_container_index = index_character_container_slots


def _group_raw(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    value = entry.get("value", {})
    if not isinstance(value, Mapping):
        return {}
    raw = _payload(value.get("RawData", {}))
    return raw if isinstance(raw, Mapping) else {}


def _group_contains_player(raw: Mapping[str, Any], target_uid: str) -> bool:
    players = raw.get("players", [])
    if isinstance(players, list):
        for player in players:
            if isinstance(player, Mapping) and uid_matches(
                player.get("player_uid", player.get("PlayerUId")), target_uid
            ):
                return True

    for field_name in ("admin_player_uid", "last_guild_name_modifier_player_uid"):
        if uid_matches(raw.get(field_name), target_uid):
            return True

    # Older/newer group raw-data layouts may omit ``players`` while retaining
    # the player handle in this list.
    handles = raw.get("individual_character_handle_ids", [])
    if isinstance(handles, list):
        for handle in handles:
            if isinstance(handle, Mapping) and uid_matches(
                handle.get("guid", handle.get("player_uid")), target_uid
            ):
                return True
    return False


def build_base_worker_container_index(
    level_data: Any, target_uid: Any
) -> dict[str, BaseWorkerContainer]:
    """Index worker containers belonging to the target player's guild.

    Guild membership proves only shared access, not individual ownership.
    Records reached through this index therefore remain inferred and read-only
    unless their own ``OwnerPlayerUId`` exactly matches the target.
    """

    target = normalize_uid(target_uid)
    world = _world_data(level_data)
    group_entries = _array_values(world.get("GroupSaveDataMap", {}))

    guild_ids: set[str] = set()
    guild_base_ids: dict[str, str] = {}
    for entry in group_entries:
        if not isinstance(entry, Mapping):
            continue
        raw = _group_raw(entry)
        if not raw or not _group_contains_player(raw, target):
            continue

        value = entry.get("value", {})
        group_type = raw.get("group_type")
        if not group_type and isinstance(value, Mapping):
            group_type = property_scalar(value.get("GroupType"))
        if group_type and str(group_type) != "EPalGroupType::Guild":
            continue

        guild_id = _identifier(raw.get("group_id")) or _identifier(entry.get("key"))
        if not guild_id:
            continue
        guild_ids.add(guild_id)
        for base_id_value in raw.get("base_ids", []) or ():
            base_id = _identifier(base_id_value)
            if base_id:
                guild_base_ids[base_id] = guild_id

    result: dict[str, BaseWorkerContainer] = {}
    base_entries = _array_values(world.get("BaseCampSaveData", {}))
    for base_index, entry in enumerate(base_entries):
        if not isinstance(entry, Mapping):
            continue
        value = entry.get("value", {})
        if not isinstance(value, Mapping):
            continue
        raw = _payload(value.get("RawData", {}))
        raw = raw if isinstance(raw, Mapping) else {}
        base_id = _identifier(raw.get("id")) or _identifier(entry.get("key"))
        guild_id = _identifier(raw.get("group_id_belong_to"))
        if guild_id not in guild_ids:
            guild_id = guild_base_ids.get(base_id or "")
        if not guild_id:
            continue

        worker_director = _payload(value.get("WorkerDirector", {}))
        if not isinstance(worker_director, Mapping):
            continue
        worker_raw = _payload(worker_director.get("RawData", {}))
        if not isinstance(worker_raw, Mapping):
            continue
        container_id = _identifier(worker_raw.get("container_id"))
        if not container_id:
            continue
        result[container_id] = BaseWorkerContainer(
            container_id=container_id,
            base_camp_id=base_id,
            guild_id=guild_id,
            source_path=f".worldSaveData.BaseCampSaveData.value[{base_index}]",
        )
    return result


def _save_parameter(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    value = entry.get("value", {})
    if not isinstance(value, Mapping):
        return {}
    raw = _payload(value.get("RawData", {}))
    if not isinstance(raw, Mapping):
        return {}
    obj = raw.get("object", {})
    if not isinstance(obj, Mapping):
        return {}
    save_parameter = obj.get("SaveParameter", {})
    if not isinstance(save_parameter, Mapping):
        return {}
    save_parameter = _payload(save_parameter)
    return save_parameter if isinstance(save_parameter, Mapping) else {}


def _character_instance_id(entry: Mapping[str, Any]) -> str | None:
    key = entry.get("key", {})
    if not isinstance(key, Mapping):
        return None
    return _identifier(key.get("PalInstanceId", key.get("InstanceId")))


def _slot_id_ref(
    save_parameter: Mapping[str, Any], instance_id: str
) -> ContainerSlotRef | None:
    slot_id = _payload(save_parameter.get("SlotId", {}))
    if not isinstance(slot_id, Mapping):
        return None
    container = _payload(slot_id.get("ContainerId", {}))
    if not isinstance(container, Mapping):
        return None
    container_id = _identifier(container.get("ID"))
    if not container_id:
        return None
    raw_index = property_scalar(slot_id.get("SlotIndex"))
    slot_index = (
        int(raw_index)
        if isinstance(raw_index, int) and not isinstance(raw_index, bool)
        else None
    )
    return ContainerSlotRef(
        instance_id=instance_id,
        container_id=container_id,
        slot_index=slot_index,
        source_path="CharacterSaveParameterMap.SaveParameter.SlotId",
    )


def _old_owner_uids(save_parameter: Mapping[str, Any]) -> tuple[str, ...]:
    owners: list[str] = []
    for value in _array_values(save_parameter.get("OldOwnerPlayerUIds", {})):
        owner = _nonzero_identifier(value)
        if owner and owner not in owners:
            owners.append(owner)
    return tuple(owners)


def _string_array(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in _array_values(value) if item is not None)


def _optional_int(value: Any) -> int | None:
    value = property_scalar(value)
    if isinstance(value, bool):
        return None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _optional_bool(value: Any) -> bool:
    value = property_scalar(value, False)
    return value if isinstance(value, bool) else bool(value)


def _first_ref(
    refs: tuple[ContainerSlotRef, ...], container_id: str | None
) -> ContainerSlotRef | None:
    if container_id:
        for ref in refs:
            if ref.container_id == container_id:
                return ref
    return refs[0] if refs else None


def _canonical_record_rank(record: PalRecord) -> tuple[int, int, int, int, int]:
    """Rank duplicate map entries without using mutable Pal attributes.

    Instance ID is the identity boundary.  Species, nickname, level and stats
    are deliberately absent: separate captured Pals are allowed to have
    byte-for-byte identical visible attributes.  When a damaged save contains
    duplicate CharacterSaveParameterMap keys, exact editable ownership wins
    over an inferred guild reference, followed by the strongest location
    evidence and the earliest source entry for deterministic diagnostics.
    """

    confidence_rank = {"low": 0, "medium": 1, "high": 2}[record.confidence]
    location_rank = {
        "Unslotted": 0,
        "Other": 1,
        "BaseWorker": 2,
        "PalBox": 3,
        "Party": 4,
    }[record.location]
    return (
        int(not record.readonly),
        confidence_rank,
        location_rank,
        int(bool(record.character_id)),
        -record.entry_index,
    )


def _canonicalize_records(
    records: list[PalRecord],
    entry_indexes_by_instance: Mapping[str, tuple[int, ...]],
) -> list[PalRecord]:
    """Emit at most one canonical CharacterSaveParameterMap record per ID.

    Container slots and base workers are references to an individual record,
    never additional Pal records.  A genuinely duplicated map key is a save
    integrity conflict; it remains visible once for diagnosis, but is forced
    read-only so an edit cannot update one copy while leaving another stale.
    """

    grouped: dict[str, list[PalRecord]] = {}
    order: list[str] = []
    for record in records:
        if record.instance_id not in grouped:
            grouped[record.instance_id] = []
            order.append(record.instance_id)
        grouped[record.instance_id].append(record)

    canonical: list[PalRecord] = []
    for instance_id in order:
        candidates = grouped[instance_id]
        selected = max(candidates, key=_canonical_record_rank)
        source_indexes = entry_indexes_by_instance.get(
            instance_id, tuple(item.entry_index for item in candidates)
        )
        selected.character_entry_indexes = source_indexes
        if len(source_indexes) > 1:
            selected.readonly = True
            selected.confidence = "low"
            selected.match_reason = (
                "duplicate_character_entries+" + selected.match_reason
            )
            selected.reference_warnings = tuple(
                dict.fromkeys(
                    (*selected.reference_warnings, "duplicate_character_map_instance_id")
                )
            )
        canonical.append(selected)
    return canonical


def extract_owned_pals(
    level_data: Any,
    player_save: Any | None,
    target_uid: Any,
    *,
    include_base_workers: bool = False,
    include_shared_base_workers: bool = False,
) -> list[PalRecord]:
    """Extract strict and explicitly labelled inferred Pal ownership records.

    Strict matches (exact ``OwnerPlayerUId`` and/or a container ID read from the
    target player's own save) are returned by default.  ``include_base_workers``
    is an explicit diagnostic opt-in for same-guild base workers which lack
    current individual ownership.  Such inferred records are always read-only;
    historical owner lists never grant edit permission.
    """

    target = normalize_uid(target_uid)
    world = _world_data(level_data)
    personal = get_player_container_ids(player_save) if player_save is not None else PlayerContainerIds()
    slot_index = index_character_container_slots(world)
    # Always build this index so an explicitly owned, deployed Pal receives an
    # accurate BaseWorker location.  The option controls only whether ambiguous
    # same-guild references are included as diagnostic read-only records.
    base_containers = build_base_worker_container_index(world, target)
    character_entries = _array_values(world.get("CharacterSaveParameterMap", {}))
    records: list[PalRecord] = []

    mutable_entry_indexes: dict[str, list[int]] = {}
    for entry_index, entry in enumerate(character_entries):
        if not isinstance(entry, Mapping):
            continue
        instance_id = _character_instance_id(entry)
        if instance_id and instance_id != ZERO_UID:
            mutable_entry_indexes.setdefault(instance_id, []).append(entry_index)
    entry_indexes_by_instance = {
        instance_id: tuple(indexes)
        for instance_id, indexes in mutable_entry_indexes.items()
    }

    for entry_index, entry in enumerate(character_entries):
        if not isinstance(entry, Mapping):
            continue
        save_parameter = _save_parameter(entry)
        if not save_parameter or bool(
            property_scalar(save_parameter.get("IsPlayer"), False)
        ):
            continue
        instance_id = _character_instance_id(entry)
        if not instance_id or instance_id == ZERO_UID:
            continue

        character_id = property_scalar(save_parameter.get("CharacterID"), "")
        if not isinstance(character_id, str) or not character_id.strip():
            # A canonical individual Pal record always identifies its species.
            # Empty transient/object records must not appear as captured Pals.
            continue

        owner_uid = _nonzero_identifier(save_parameter.get("OwnerPlayerUId"))
        old_owner_uids = _old_owner_uids(save_parameter)
        actual_refs = tuple(slot_index.get(instance_id, ()))
        refs = list(actual_refs)
        declared_ref = _slot_id_ref(save_parameter, instance_id)
        if declared_ref and not any(
            ref.container_id == declared_ref.container_id
            and ref.slot_index == declared_ref.slot_index
            for ref in refs
        ):
            refs.append(declared_ref)
        all_refs = tuple(refs)

        # SaveParameter.SlotId belongs to the canonical individual record and
        # is authoritative when stale container slots still reference the same
        # InstanceId.  All physical references remain attached for diagnostics.
        location_refs = (declared_ref,) if declared_ref else actual_refs
        reference_warnings: list[str] = []
        if declared_ref and not any(
            ref.container_id == declared_ref.container_id
            and ref.slot_index == declared_ref.slot_index
            for ref in actual_refs
        ):
            reference_warnings.append("declared_slot_missing_from_container_index")
        distinct_physical_slots = {
            (ref.container_id, ref.slot_index) for ref in actual_refs
        }
        if len(actual_refs) > len(distinct_physical_slots):
            reference_warnings.append("duplicate_container_slot_reference")
        if len(distinct_physical_slots) > 1:
            reference_warnings.append("multiple_container_slot_references")

        party_ref = _first_ref(location_refs, personal.party_container_id)
        if party_ref and party_ref.container_id != personal.party_container_id:
            party_ref = None
        box_ref = _first_ref(location_refs, personal.pal_box_container_id)
        if box_ref and box_ref.container_id != personal.pal_box_container_id:
            box_ref = None
        base_ref = next(
            (ref for ref in location_refs if ref.container_id in base_containers), None
        )

        strict_owner = owner_uid == target
        selected_ref: ContainerSlotRef | None = None
        base_context: BaseWorkerContainer | None = None
        location: PalLocation
        reason: str
        confidence: OwnershipConfidence
        readonly: bool

        if party_ref or box_ref:
            selected_ref = party_ref or box_ref
            location = "Party" if party_ref else "PalBox"
            if strict_owner:
                reason = "owner_uid+player_container"
                confidence = "high"
                readonly = False
            elif owner_uid is None:
                # The personal container is strong discovery evidence, but
                # editing requires an explicit OwnerPlayerUId so this record
                # receives the same read-only state in CLI, GUI and JSON.
                reason = "player_container_owner_missing"
                confidence = "medium"
                readonly = True
            else:
                # Keep the conflict visible for diagnosis, but never authorize
                # editing a Pal whose explicit owner is another player.
                reason = "player_container_owner_conflict"
                confidence = "low"
                readonly = True
        elif strict_owner:
            if base_ref:
                selected_ref = base_ref
                base_context = base_containers[base_ref.container_id]
                location = "BaseWorker"
                reason = "owner_uid+guild_base_worker"
            elif location_refs:
                selected_ref = location_refs[0]
                location = "Other"
                reason = "owner_uid"
            else:
                location = "Unslotted"
                reason = "owner_uid"
            confidence = "high"
            readonly = False
        elif base_ref and include_base_workers:
            selected_ref = base_ref
            base_context = base_containers[base_ref.container_id]
            location = "BaseWorker"
            confidence = "low"
            readonly = True
            if target in old_owner_uids:
                reason = "guild_base_worker+old_owner_history"
            elif include_shared_base_workers:
                reason = (
                    "guild_base_worker_owner_conflict"
                    if owner_uid
                    else "guild_base_worker_shared"
                )
            else:
                continue
        else:
            continue

        nickname = property_scalar(save_parameter.get("NickName"), "")
        source_path = (
            f".worldSaveData.CharacterSaveParameterMap.value[{entry_index}]"
        )
        records.append(
            PalRecord(
                pal_instance_id=instance_id,
                instance_id=instance_id,
                owner_uid=owner_uid,
                location=location,
                container_id=selected_ref.container_id if selected_ref else None,
                slot_index=selected_ref.slot_index if selected_ref else None,
                match_reason=reason,
                confidence=confidence,
                readonly=readonly,
                entry_index=entry_index,
                source_path=source_path,
                character_id=str(character_id or ""),
                nickname=str(nickname or ""),
                level=_optional_int(save_parameter.get("Level")),
                passive_skills=_string_array(
                    save_parameter.get("PassiveSkillList", {})
                ),
                active_skills=_string_array(save_parameter.get("EquipWaza", {})),
                work_suitability_added_ranks=_stored_work_suitability(
                    dict(save_parameter)
                ),
                hp_iv=_optional_int(save_parameter.get("Talent_HP")),
                attack_iv=_optional_int(save_parameter.get("Talent_Shot")),
                defense_iv=_optional_int(save_parameter.get("Talent_Defense")),
                awakening=_optional_bool(save_parameter.get("bIsAwakening")),
                friendship_points=_optional_int(save_parameter.get("FriendshipPoint")),
                favorite_index=_optional_int(save_parameter.get("FavoriteIndex")),
                is_rare_pal=_optional_bool(save_parameter.get("IsRarePal")),
                is_imported_character=_optional_bool(
                    save_parameter.get("bImportedCharacter")
                ),
                old_owner_uids=old_owner_uids,
                guild_id=base_context.guild_id if base_context else None,
                base_camp_id=base_context.base_camp_id if base_context else None,
                container_refs=all_refs,
                character_entry_indexes=(entry_index,),
                reference_warnings=tuple(reference_warnings),
                entry=entry,
                save_parameter=save_parameter,
            )
        )

    return _canonicalize_records(records, entry_indexes_by_instance)


# Friendly aliases for CLI/GUI call sites.
extract_player_pals = extract_owned_pals
list_owned_pals = extract_owned_pals


__all__ = [
    "BaseWorkerContainer",
    "ContainerSlotRef",
    "OwnershipConfidence",
    "PalLocation",
    "PalRecord",
    "PlayerContainerIds",
    "build_base_worker_container_index",
    "build_character_container_index",
    "extract_owned_pals",
    "extract_player_pals",
    "get_player_container_ids",
    "index_character_container_slots",
    "list_owned_pals",
    "property_scalar",
]
