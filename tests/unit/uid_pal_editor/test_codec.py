from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from tests.dynamic_importer import import_from


codec = import_from("uid_pal_editor.codec")


class _FallbackReader:
    def __init__(self, payload: bytes, *, strings=(), guid="struct-guid", optional=None):
        self.data = io.BytesIO(payload)
        self._strings = iter(strings)
        self._guid = guid
        self._optional = optional

    def fstring(self):
        return next(self._strings)

    def guid(self):
        return self._guid

    def optional_guid(self):
        return self._optional

    def read(self, size):
        return self.data.read(size)


class _RecordingWriter:
    def __init__(self):
        self.calls: list[tuple] = []
        self.payload = bytearray()

    def fstring(self, value):
        self.calls.append(("fstring", value))

    def guid(self, value):
        self.calls.append(("guid", value))

    def optional_guid(self, value):
        self.calls.append(("optional_guid", value))

    def write(self, value):
        self.calls.append(("write", bytes(value)))
        self.payload.extend(value)


def test_hash_and_save_format_helpers_are_deterministic():
    data = b"palworld"
    assert codec.sha256_bytes(data) == hashlib.sha256(data).hexdigest().upper()
    assert codec.format_name(b"\0" * 8 + b"PlM") == "PLM/Oodle"
    assert codec.format_name(b"\0" * 8 + b"PlZ") == "PLZ/zlib"
    assert codec.format_name(b"\0" * 8 + b"CNK") == "CNK/zlib"
    assert codec.format_name(b"\0" * 8 + b"???").startswith("不明")


def test_safe_custom_codec_uses_normal_decoder_and_encoder_when_they_succeed():
    calls: list[tuple] = []

    def decode(reader, type_name, size, path):
        calls.append(("decode", type_name, size, path))
        return {"value": reader.read(size)}

    def encode(writer, property_type, prop):
        calls.append(("encode", property_type, prop["value"], prop["__skip__"]))
        writer.write(prop["value"])
        return len(prop["value"])

    safe_decode, safe_encode = codec.safe_custom_properties(
        {".example": (decode, encode)}
    )[".example"]
    reader = _FallbackReader(b"abc")

    decoded = safe_decode(reader, "ArrayProperty", 3, ".example")
    writer = _RecordingWriter()
    written = safe_encode(writer, "ArrayProperty", decoded)

    assert decoded == {"value": b"abc", "__skip__": False}
    assert written == 3
    assert bytes(writer.payload) == b"abc"
    assert calls == [
        ("decode", "ArrayProperty", 3, ".example"),
        ("encode", "ArrayProperty", b"abc", False),
    ]


@pytest.mark.parametrize(
    ("property_type", "strings", "expected_metadata", "extra"),
    [
        (
            "ArrayProperty",
            ("StructProperty",),
            [("fstring", "StructProperty"), ("optional_guid", "optional-guid")],
            {"array_type": "StructProperty"},
        ),
        (
            "MapProperty",
            ("StructProperty", "Int64Property"),
            [
                ("fstring", "StructProperty"),
                ("fstring", "Int64Property"),
                ("optional_guid", "optional-guid"),
            ],
            {"key_type": "StructProperty", "value_type": "Int64Property"},
        ),
        (
            "StructProperty",
            ("SomeStruct",),
            [
                ("fstring", "SomeStruct"),
                ("guid", "struct-guid"),
                ("optional_guid", "optional-guid"),
            ],
            {"struct_type": "SomeStruct", "struct_id": "struct-guid"},
        ),
    ],
)
def test_safe_custom_codec_retains_exact_opaque_payload_after_decoder_failure(
    property_type, strings, expected_metadata, extra
):
    payload = b"\x00opaque\xffpayload"

    def fail_after_consuming_bytes(reader, *_args):
        assert reader.read(4) == payload[:4]
        raise ValueError("new Palworld layout")

    def should_not_encode(*_args):
        raise AssertionError("opaque properties must bypass the custom encoder")

    safe_decode, safe_encode = codec.safe_custom_properties(
        {".world.NewData": (fail_after_consuming_bytes, should_not_encode)}
    )[".world.NewData"]
    reader = _FallbackReader(
        payload,
        strings=strings,
        guid="struct-guid",
        optional="optional-guid",
    )

    decoded = safe_decode(
        reader, property_type, len(payload), ".world.NewData"
    )

    assert decoded["__skip__"] is True
    assert decoded["skip_type"] == property_type
    assert decoded["value"] == payload
    assert decoded["id"] == "optional-guid"
    for key, value in extra.items():
        assert decoded[key] == value

    writer = _RecordingWriter()
    encoded_size = safe_encode(writer, property_type, decoded)
    assert encoded_size == len(payload)
    assert bytes(writer.payload) == payload
    assert writer.calls[:-1] == expected_metadata
    assert writer.calls[-1] == ("write", payload)
    assert decoded["__skip__"] is True
    assert decoded["skip_type"] == property_type

    # GUI previews, dry-runs and final validation may serialize the same tree
    # repeatedly. Opaque nodes must remain writable after the first pass.
    second_writer = _RecordingWriter()
    assert safe_encode(second_writer, property_type, decoded) == len(payload)
    assert bytes(second_writer.payload) == payload


def test_safe_custom_codec_refuses_opaque_fallback_without_known_metadata_shape():
    def fail(*_args):
        raise ValueError("decoder failed")

    safe_decode, _ = codec.safe_custom_properties({".x": (fail, fail)})[".x"]
    with pytest.raises(RuntimeError, match="安全に保持できません"):
        safe_decode(_FallbackReader(b"opaque"), "NewProperty", 6, ".x")


def test_safe_custom_codec_reports_unsupported_opaque_encode_in_japanese():
    writer = _RecordingWriter()

    with pytest.raises(RuntimeError, match="エンコードできません") as caught:
        codec._skip_encode(
            writer,
            "FutureProperty",
            {"value": b"opaque"},
        )

    assert "FutureProperty" in str(caught.value)


def test_walk_opaque_uses_japanese_fallback_labels():
    assert list(codec.walk_opaque({"raw_unknown": True})) == [("$", "不明")]
    assert list(codec.walk_opaque({"__skip__": True})) == [("$", "カスタム")]


def test_walk_opaque_reports_unknown_and_failed_custom_nodes_without_bytes():
    value = {
        "unknown": {
            "type": "FutureProperty",
            "raw_unknown": True,
            "raw_unknown_body": b"secret",
        },
        "nested": [
            {
                "skip_type": "MapProperty",
                "__skip__": True,
                "value": b"opaque",
            }
        ],
    }

    assert list(codec.walk_opaque(value)) == [
        ("$.unknown", "FutureProperty"),
        ("$.nested[0]", "MapProperty"),
    ]


def test_decode_save_is_read_only_and_collects_opaque_paths(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "Level.sav"
    compressed = b"\0" * 8 + b"PlM" + b"compressed"
    source.write_bytes(compressed)
    fake_gvas = type(
        "FakeGvas",
        (),
        {
            "properties": {
                "future": {
                    "type": "FutureProperty",
                    "raw_unknown": True,
                    "value": b"raw",
                }
            }
        },
    )()
    observations: dict = {}

    def fake_decompress(data):
        observations["compressed"] = data
        return b"decoded-gvas", 49

    def fake_read(data, *, type_hints, custom_properties):
        observations["gvas"] = data
        observations["custom"] = custom_properties
        observations["hints"] = type_hints
        return fake_gvas

    monkeypatch.setattr(codec, "decompress_sav_to_gvas", fake_decompress)
    monkeypatch.setattr(codec.GvasFile, "read", staticmethod(fake_read))

    decoded = codec.decode_save(source)

    assert source.read_bytes() == compressed
    assert decoded.path == source.resolve()
    assert decoded.compressed_bytes == compressed
    assert decoded.gvas_bytes == b"decoded-gvas"
    assert decoded.save_type == 49
    assert decoded.save_format == "PLM/Oodle"
    assert decoded.opaque_paths == [("$.future", "FutureProperty")]
    assert observations["compressed"] == compressed
    assert observations["gvas"] == b"decoded-gvas"
    assert observations["custom"] is decoded.custom_properties


def test_decoded_save_serializes_in_memory_and_deep_clone_is_independent(monkeypatch):
    class FakeGvas:
        def __init__(self):
            self.properties = {"nested": {"value": 1}}
            self.writes: list[dict] = []

        def write(self, custom):
            self.writes.append(custom)
            return b"gvas"

    fake_gvas = FakeGvas()
    decoded = codec.DecodedSave(
        path=Path("Level.sav"),
        compressed_bytes=b"source",
        gvas_bytes=b"gvas",
        save_type=49,
        gvas=fake_gvas,
        custom_properties={".x": (lambda: None, lambda: None)},
    )
    monkeypatch.setattr(
        codec,
        "compress_gvas_to_sav",
        lambda raw, save_type: b"sav:" + str(save_type).encode() + b":" + raw,
    )

    assert decoded.gvas_roundtrip_is_identical()
    assert decoded.serialize_sav() == b"sav:49:gvas"
    clone = codec.clone_gvas(fake_gvas)
    clone.properties["nested"]["value"] = 2
    assert fake_gvas.properties["nested"]["value"] == 1
