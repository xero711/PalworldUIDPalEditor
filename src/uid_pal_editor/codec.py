from __future__ import annotations

import copy
import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import bootstrap as _bootstrap  # noqa: F401 - initializes the local engine

from palsav.core import compress_gvas_to_sav, decompress_sav_to_gvas
from palsav.gvas import GvasFile
from palsav.paltypes import PALWORLD_CUSTOM_PROPERTIES, PALWORLD_TYPE_HINTS


logger = logging.getLogger(__name__)


def _skip_decode(reader: Any, type_name: str, size: int, path: str) -> dict[str, Any]:
    if type_name == "ArrayProperty":
        return {
            "skip_type": type_name,
            "array_type": reader.fstring(),
            "id": reader.optional_guid(),
            "value": reader.read(size),
        }
    if type_name == "MapProperty":
        return {
            "skip_type": type_name,
            "key_type": reader.fstring(),
            "value_type": reader.fstring(),
            "id": reader.optional_guid(),
            "value": reader.read(size),
        }
    if type_name == "StructProperty":
        return {
            "skip_type": type_name,
            "struct_type": reader.fstring(),
            "struct_id": reader.guid(),
            "id": reader.optional_guid(),
            "value": reader.read(size),
        }
    raise RuntimeError(
        "解析に失敗したカスタムプロパティを安全に保持できません: "
        f"種類={type_name}, パス={path}"
    )


def _skip_encode(writer: Any, property_type: str, properties: dict[str, Any]) -> int:
    # Serialization must be observational: callers may perform several
    # round-trips before deciding to save.  Keep the opaque/custom markers on
    # the decoded node instead of popping them during the first write.
    if property_type == "ArrayProperty":
        writer.fstring(properties["array_type"])
        writer.optional_guid(properties.get("id"))
    elif property_type == "MapProperty":
        writer.fstring(properties["key_type"])
        writer.fstring(properties["value_type"])
        writer.optional_guid(properties.get("id"))
    elif property_type == "StructProperty":
        writer.fstring(properties["struct_type"])
        writer.guid(properties["struct_id"])
        writer.optional_guid(properties.get("id"))
    else:
        raise RuntimeError(
            f"不透明なカスタムプロパティをエンコードできません: 種類={property_type}"
        )
    payload = properties["value"]
    writer.write(payload)
    return len(payload)


def safe_custom_properties(
    base: dict[str, tuple[Callable, Callable]] | None = None,
) -> dict[str, tuple[Callable, Callable]]:
    """Wrap custom codecs so decoder failures retain their exact payload bytes."""

    base = PALWORLD_CUSTOM_PROPERTIES if base is None else base
    result: dict[str, tuple[Callable, Callable]] = {}

    for registered_path, (decode_fn, encode_fn) in base.items():
        def safe_decode(
            reader: Any,
            type_name: str,
            size: int,
            actual_path: str,
            _decode: Callable = decode_fn,
        ) -> dict[str, Any]:
            start = reader.data.tell()
            try:
                decoded = _decode(reader, type_name, size, actual_path)
                decoded["__skip__"] = False
                return decoded
            except Exception as exc:
                logger.warning(
                    "カスタムデコーダー%sが%sで失敗しました: %s; 不透明バイトとして保持します",
                    getattr(_decode, "__name__", repr(_decode)),
                    actual_path,
                    exc,
                )
                reader.data.seek(start)
                decoded = _skip_decode(reader, type_name, size, actual_path)
                decoded["__skip__"] = True
                return decoded

        def safe_encode(
            writer: Any,
            property_type: str,
            properties: dict[str, Any],
            _encode: Callable = encode_fn,
        ) -> int:
            if properties.get("__skip__"):
                return _skip_encode(writer, property_type, properties)
            return _encode(writer, property_type, properties)

        result[registered_path] = (safe_decode, safe_encode)
    return result


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def format_name(data: bytes) -> str:
    # Palworld's container header stores the compression magic at offset 8.
    magic = bytes(data[8:11])
    return {
        b"PlM": "PLM/Oodle",
        b"PlZ": "PLZ/zlib",
        b"CNK": "CNK/zlib",
    }.get(magic, f"不明（{magic!r}）")


def walk_opaque(value: Any, path: str = "$") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        if value.get("raw_unknown"):
            yield path, str(value.get("type") or value.get("skip_type") or "不明")
        if value.get("__skip__"):
            yield path, str(value.get("skip_type") or value.get("type") or "カスタム")
        for key, child in value.items():
            if key in {"raw_unknown_body", "value"} and isinstance(child, (bytes, bytearray)):
                continue
            yield from walk_opaque(child, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from walk_opaque(child, f"{path}[{index}]")


@dataclass(slots=True)
class DecodedSave:
    path: Path
    compressed_bytes: bytes
    gvas_bytes: bytes
    save_type: int
    gvas: GvasFile
    custom_properties: dict[str, tuple[Callable, Callable]] = field(repr=False)
    opaque_paths: list[tuple[str, str]] = field(default_factory=list)

    @property
    def compressed_size(self) -> int:
        return len(self.compressed_bytes)

    @property
    def decompressed_size(self) -> int:
        return len(self.gvas_bytes)

    @property
    def source_sha256(self) -> str:
        return sha256_bytes(self.compressed_bytes)

    @property
    def save_format(self) -> str:
        return format_name(self.compressed_bytes)

    def serialize_gvas(self) -> bytes:
        return self.gvas.write(self.custom_properties)

    def serialize_sav(self) -> bytes:
        return compress_gvas_to_sav(self.serialize_gvas(), int(self.save_type))

    def gvas_roundtrip_is_identical(self) -> bool:
        return self.serialize_gvas() == self.gvas_bytes


def decode_save(path: str | Path) -> DecodedSave:
    save_path = Path(path).resolve()
    compressed = save_path.read_bytes()
    logger.info("ファイルを開いています: %s", save_path)
    logger.info(
        "セーブ形式: %s; 圧縮状態のサイズ: %s バイト",
        format_name(compressed),
        len(compressed),
    )
    gvas_bytes, save_type = decompress_sav_to_gvas(compressed)
    logger.info("展開後のサイズ: %s バイト", len(gvas_bytes))
    custom = safe_custom_properties()
    gvas = GvasFile.read(
        gvas_bytes,
        type_hints=PALWORLD_TYPE_HINTS,
        custom_properties=custom,
    )
    opaque = list(walk_opaque(gvas.properties))
    logger.info("GVAS読み込み成功; 不透明／未知プロパティ: %s", len(opaque))
    return DecodedSave(
        path=save_path,
        compressed_bytes=compressed,
        gvas_bytes=gvas_bytes,
        save_type=int(save_type),
        gvas=gvas,
        custom_properties=custom,
        opaque_paths=opaque,
    )


def validate_encoded_save(
    data: bytes,
    *,
    custom_properties: dict[str, tuple[Callable, Callable]] | None = None,
) -> GvasFile:
    raw_gvas, _ = decompress_sav_to_gvas(data)
    return GvasFile.read(
        raw_gvas,
        type_hints=PALWORLD_TYPE_HINTS,
        custom_properties=custom_properties or safe_custom_properties(),
    )


def clone_gvas(gvas: GvasFile) -> GvasFile:
    """Deep-copy a GVAS graph without converting UUID or byte objects."""

    return copy.deepcopy(gvas)
