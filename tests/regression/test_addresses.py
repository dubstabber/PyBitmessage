"""
Regression tests for :mod:`addresses` -- Bitmessage address encoding and the
varint primitives used throughout the wire protocol.

``addresses`` imports and works cleanly on Python 3.14, so these are all
green-now guards. Varint and Base58 are load-bearing for the protocol parser,
so locking their exact behavior protects the byte-for-byte wire format across
the port.
"""
import pytest

import addresses

pytestmark = pytest.mark.network


# --------------------------------------------------------------------------- #
# Varint (CompactSize-style integer) encoding                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "value, expected_len",
    [
        (0, 1),
        (1, 1),
        (252, 1),          # last single-byte value
        (253, 3),          # 0xfd + uint16
        (0xFFFF, 3),
        (0x10000, 5),      # 0xfe + uint32
        (0xFFFFFFFF, 5),
        (0x100000000, 9),  # 0xff + uint64
        (0xFFFFFFFFFFFFFFFF, 9),
    ],
)
def test_varint_encoding_lengths(value, expected_len):
    encoded = addresses.encodeVarint(value)
    assert len(encoded) == expected_len


@pytest.mark.parametrize(
    "value",
    [0, 1, 252, 253, 0xFFFF, 0x10000, 0xFFFFFFFF, 0x100000000, 2 ** 64 - 1],
)
def test_varint_roundtrip(value):
    encoded = addresses.encodeVarint(value)
    decoded, consumed = addresses.decodeVarint(encoded)
    assert decoded == value
    assert consumed == len(encoded)


def test_varint_known_vectors():
    """Fixed encodings guard against endianness / prefix drift."""
    assert addresses.encodeVarint(0) == b"\x00"
    assert addresses.encodeVarint(252) == b"\xfc"
    assert addresses.encodeVarint(253) == b"\xfd\x00\xfd"
    assert addresses.encodeVarint(0x10000) == b"\xfe\x00\x01\x00\x00"


# --------------------------------------------------------------------------- #
# Address encode/decode                                                       #
# --------------------------------------------------------------------------- #
def test_address_roundtrip_v4():
    ripe = bytes(range(20))  # deterministic 20-byte ripe
    address = addresses.encodeAddress(4, 1, ripe)
    assert address.startswith("BM-")
    status, version, stream, decoded_ripe = addresses.decodeAddress(address)
    assert status == "success"
    assert version == 4
    assert stream == 1
    # v4 addresses drop leading NUL bytes from the ripe; compare normalized.
    assert decoded_ripe.rjust(20, b"\x00") == ripe.rjust(20, b"\x00")


def test_address_roundtrip_v3():
    ripe = bytes(range(1, 21))
    address = addresses.encodeAddress(3, 1, ripe)
    status, version, stream, decoded_ripe = addresses.decodeAddress(address)
    assert status == "success"
    assert version == 3
    assert stream == 1


def test_decode_rejects_corrupted_checksum():
    ripe = bytes(range(20))
    address = addresses.encodeAddress(4, 1, ripe)
    # Flip a character in the payload to break the double-sha512 checksum.
    corrupted = address[:-2] + ("a" if address[-2] != "a" else "b") + address[-1]
    status, _, _, _ = addresses.decodeAddress(corrupted)
    assert status != "success"


def test_decode_handles_missing_bm_prefix_gracefully():
    """A non-address string must return a failure status, not raise."""
    status, _, _, _ = addresses.decodeAddress("not-an-address")
    assert status != "success"
