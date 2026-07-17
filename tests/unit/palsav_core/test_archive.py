from __future__ import annotations
import uuid
import pytest
from tests.dynamic_importer import import_from

_archive = import_from('palsav.archive')
UUID = _archive.UUID
FArchiveReader = _archive.FArchiveReader
FArchiveWriter = _archive.FArchiveWriter
uuid_reader = _archive.uuid_reader
uuid_writer = _archive.uuid_writer


def test_uuid_from_str():
    u = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    assert isinstance(u, UUID)
    assert str(u) == '00112233-4455-6677-8899-aabbccddeeff'


def test_uuid_from_hex():
    raw = b'\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\xcc\xdd\xee\xff'
    u = UUID(raw)
    assert str(u) == '33221100-7766-5544-bbaa-9988ffeeddcc'


def test_uuid_bytes_roundtrip():
    raw = b'\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\xcc\xdd\xee\xff'
    u = UUID(raw)
    assert u.raw_bytes == raw
    assert len(u.raw_bytes) == 16


def test_uuid_equality():
    u1 = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    u2 = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    u3 = UUID.from_str('00112233-4455-6677-8899-aabbccddee00')
    assert u1 == u2
    assert u1 != u3


def test_uuid_hashable():
    u1 = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    u2 = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    s = {u1, u2}
    assert len(s) == 1


def test_uuid_compatible_with_stdlib():
    u = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    std_u = uuid.UUID('00112233-4455-6677-8899-aabbccddeeff')
    assert u.UUID() == std_u


def test_uuid_repr():
    u = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    r = repr(u)
    assert 'UUID' in r or '00112233' in r


def test_farchive_reader_basic():
    data = b'\x01\x00\x00\x00'
    reader = FArchiveReader(data)
    val = reader.u32()
    assert val == 1
    assert reader.eof()


def test_farchive_reader_u32():
    data = b'\xff\xff\xff\xff\x00\x00\x00\x80'
    reader = FArchiveReader(data)
    assert reader.u32() == 4294967295
    assert reader.i32() == -2147483648


def test_farchive_reader_fstring():
    data = b'\x06\x00\x00\x00Hello\x00'
    reader = FArchiveReader(data)
    assert reader.fstring() == 'Hello'


def test_farchive_reader_empty_string():
    data = b'\x00\x00\x00\x00'
    reader = FArchiveReader(data)
    assert reader.fstring() == ''


def test_farchive_writer_u32():
    writer = FArchiveWriter()
    writer.u32(42)
    result = writer.bytes()
    assert result == b'\x2a\x00\x00\x00'


def test_farchive_writer_fstring():
    writer = FArchiveWriter()
    writer.fstring('test')
    result = writer.bytes()
    assert result == b'\x05\x00\x00\x00test\x00'


def test_farchive_roundtrip():
    writer = FArchiveWriter()
    writer.u32(100)
    writer.fstring('roundtrip')
    writer.i32(-42)
    data = writer.bytes()
    reader = FArchiveReader(data)
    assert reader.u32() == 100
    assert reader.fstring() == 'roundtrip'
    assert reader.i32() == -42
    assert reader.eof()


@pytest.mark.parametrize(
    ('type_name', 'value', 'encoded'),
    [
        ('Int64Property', -0x0102030405060708, b'\xf8\xf8\xf9\xfa\xfb\xfc\xfd\xfe'),
        ('UInt64Property', 0xFEDCBA9876543210, b'\x10\x32\x54\x76\x98\xba\xdc\xfe'),
    ],
)
def test_farchive_64_bit_property_roundtrip(type_name, value, encoded):
    writer = FArchiveWriter()
    writer.property({'type': type_name, 'id': None, 'value': value})
    data = writer.bytes()

    reader = FArchiveReader(data)
    assert reader.fstring() == type_name
    assert reader.u64() == 8
    assert reader.read(1) == b'\x00'
    assert reader.read(8) == encoded
    assert reader.eof()

    reader = FArchiveReader(data)
    decoded_type = reader.fstring()
    decoded_size = reader.u64()
    decoded = reader.property(decoded_type, decoded_size, '.Value')
    assert decoded == {'id': None, 'value': value, 'type': type_name}
    assert reader.eof()


@pytest.mark.parametrize(
    ('type_name', 'value', 'encoded'),
    [
        ('Int64Property', -0x0102030405060708, b'\xf8\xf8\xf9\xfa\xfb\xfc\xfd\xfe'),
        ('UInt64Property', 0xFEDCBA9876543210, b'\x10\x32\x54\x76\x98\xba\xdc\xfe'),
    ],
)
def test_farchive_64_bit_map_value_roundtrip(type_name, value, encoded):
    writer = FArchiveWriter()
    writer.prop_value(type_name, None, value)
    assert writer.bytes() == encoded

    reader = FArchiveReader(encoded)
    assert reader.prop_value(type_name, None, '.Map.Value') == value
    assert reader.eof()


@pytest.mark.parametrize(
    ('array_type', 'values'),
    [
        ('IntProperty', [-2147483648, -1, 0, 2147483647]),
        ('UInt16Property', [0, 1, 65535]),
        ('UInt32Property', [0, 1, 4294967295]),
        ('Int64Property', [-(2**63), -1, 0, 2**63 - 1]),
        ('UInt64Property', [0, 1, 2**64 - 1]),
    ],
)
def test_farchive_integer_array_roundtrip(array_type, values):
    writer = FArchiveWriter()
    writer.array_property(array_type, {'values': values})
    data = writer.bytes()

    reader = FArchiveReader(data)
    decoded = reader.array_property(array_type, len(data), '.Values')
    assert decoded == {'values': values}
    assert reader.eof()


def _roundtrip_single_property(prop):
    writer = FArchiveWriter()
    writer.property(prop)
    encoded = writer.bytes()
    reader = FArchiveReader(encoded)
    type_name = reader.fstring()
    size = reader.u64()
    decoded = reader.property(type_name, size, '.FutureValue')
    assert reader.eof()
    rewritten = FArchiveWriter()
    rewritten.property(decoded)
    assert rewritten.bytes() == encoded
    return decoded


def test_unknown_simple_property_is_preserved_opaquely():
    payload = b'\x10\x20\x30\x40\x50'
    decoded = _roundtrip_single_property(
        {
            'type': 'FutureScalarProperty',
            'id': None,
            'value': payload,
            'raw_unknown': True,
            'raw_unknown_simple': True,
        }
    )
    assert decoded['value'] == payload
    assert decoded['raw_unknown_simple'] is True


def test_unknown_array_element_type_is_preserved_opaquely():
    raw_body = b'\x02\x00\x00\x00future-array-payload'
    decoded = _roundtrip_single_property(
        {
            'type': 'ArrayProperty',
            'array_type': 'FutureElementProperty',
            'id': None,
            'value': {
                'values': [],
                'raw_unknown': True,
                'raw_unknown_body': raw_body,
            },
        }
    )
    assert decoded['value']['raw_unknown_body'] == raw_body
    assert decoded['value']['raw_unknown'] is True


def test_unknown_map_element_type_is_preserved_opaquely():
    raw_body = b'\x00\x00\x00\x00\x01\x00\x00\x00future-map-payload'
    decoded = _roundtrip_single_property(
        {
            'type': 'MapProperty',
            'key_type': 'NameProperty',
            'value_type': 'FutureElementProperty',
            'key_struct_type': None,
            'value_struct_type': None,
            'id': None,
            'value': [],
            'raw_unknown': True,
            'raw_unknown_body': raw_body,
        }
    )
    assert decoded['raw_unknown_body'] == raw_body
    assert decoded['raw_unknown'] is True


def test_unknown_set_element_type_is_preserved_opaquely():
    raw_body = b'\x00\x00\x00\x00\x02\x00\x00\x00future-set-payload'
    decoded = _roundtrip_single_property(
        {
            'type': 'SetProperty',
            'set_type': 'FutureElementProperty',
            'struct_type': None,
            'id': None,
            'value': [],
            'raw_unknown': True,
            'raw_unknown_body': raw_body,
        }
    )
    assert decoded['raw_unknown_body'] == raw_body
    assert decoded['raw_unknown'] is True


@pytest.mark.parametrize(
    ('type_name', 'value'),
    [('Int16Property', -32768), ('DoubleProperty', 1234.5)],
)
def test_additional_numeric_property_roundtrip(type_name, value):
    decoded = _roundtrip_single_property(
        {'type': type_name, 'id': None, 'value': value}
    )
    assert decoded['value'] == value


def test_uuid_reader():
    raw_uuid = b'\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\xcc\xdd\xee\xff'
    reader = FArchiveReader(raw_uuid)
    result = uuid_reader(reader)
    assert isinstance(result, UUID)
    assert str(result) == '33221100-7766-5544-bbaa-9988ffeeddcc'


def test_uuid_writer():
    u = UUID.from_str('00112233-4455-6677-8899-aabbccddeeff')
    writer = FArchiveWriter()
    uuid_writer(writer, u)
    assert writer.bytes() == b'\x33\x22\x11\x00\x77\x66\x55\x44\xbb\xaa\x99\x88\xff\xee\xdd\xcc'
