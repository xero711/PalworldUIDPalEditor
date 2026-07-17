"""UID-scoped Palworld save inspection and editing support."""

from .deletion import (
    DeletePalResult,
    PalDeletionError,
    assert_pal_references_absent,
    delete_owned_pals,
    pal_reference_counts,
)
from .duplication import (
    DuplicatePalResult,
    PalBoxFullError,
    PalDuplicationError,
    duplicate_owned_pal,
)
from .identifiers import (
    UID_HEX_LENGTH,
    UIDValidationError,
    ZERO_UID,
    normalize_uid,
    recursive_find_uid_paths,
    try_normalize_uid,
    uid_matches,
)
from .pals import (
    BaseWorkerContainer,
    ContainerSlotRef,
    PalRecord,
    PlayerContainerIds,
    build_base_worker_container_index,
    build_character_container_index,
    extract_owned_pals,
    extract_player_pals,
    get_player_container_ids,
    index_character_container_slots,
    list_owned_pals,
    property_scalar,
)

__all__ = [
    "BaseWorkerContainer",
    "ContainerSlotRef",
    "DeletePalResult",
    "DuplicatePalResult",
    "PalRecord",
    "PalBoxFullError",
    "PalDeletionError",
    "PalDuplicationError",
    "PlayerContainerIds",
    "UID_HEX_LENGTH",
    "UIDValidationError",
    "ZERO_UID",
    "build_base_worker_container_index",
    "build_character_container_index",
    "assert_pal_references_absent",
    "delete_owned_pals",
    "duplicate_owned_pal",
    "extract_owned_pals",
    "extract_player_pals",
    "get_player_container_ids",
    "index_character_container_slots",
    "list_owned_pals",
    "normalize_uid",
    "pal_reference_counts",
    "property_scalar",
    "recursive_find_uid_paths",
    "try_normalize_uid",
    "uid_matches",
]
