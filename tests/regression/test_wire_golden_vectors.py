"""
Golden vectors for the wire protocol primitives and message codecs,
captured BEFORE the Phase 2 bytes sweep.

Sources of truth, in order of authority:

* **Upstream fixtures** (`src/tests/samples.py`): `sample_addr_data` is a
  real py2-era `addr` payload for 500 identical peers; `sample_object_data`
  is a real object produced by the independent `minode` implementation.
* **Spec-derived framing** computed inline with ``struct``/``hashlib``
  only, independent of ``protocol.py`` internals: header is
  ``!L12sL4s`` = magic 0xE9BEB4D9, NUL-padded command, payload length,
  ``sha512(payload)[:4]``.

These were committed as ``xfail(strict=True)`` before the Phase 2 sweep
landed (`ackDataHasAValidHeader` str ``rstrip``, ``assembleErrorMessage``
str defaults, the SIMPLE codec's removed ``string.find`` and char-counted
lengths, the EXTENDED decoder's ``"" += bytes``); with the sweep applied
they are hard guards.
"""
import hashlib
import struct
import zlib
from binascii import unhexlify

import pytest

import protocol
from class_objectProcessor import objectProcessor
from helper_msgcoding import (
    BITMESSAGE_ENCODING_EXTENDED, BITMESSAGE_ENCODING_SIMPLE,
    BITMESSAGE_ENCODING_TRIVIAL, DecompressionSizeException,
    MsgDecode, MsgEncode)
from bmconfigparser import config

pytestmark = pytest.mark.network

MAGIC = 0xE9BEB4D9

# Upstream fixture: addr payload, 500 x (1626611891, 1, 1, 127.0.0.1, 8444)
SAMPLE_ADDR_DATA = unhexlify(
    'fd01f4' + (
        '0000000060f420b30000000'
        '1000000000000000100000000000000000000ffff7f00000120fc'
    ) * 500
)
# Upstream fixture: minode-generated object (expires 1712271487, type 42,
# version 1, stream 2, payload b'HELLO')
SAMPLE_OBJECT_DATA = unhexlify(
    '00000000001be7fc00000000660f307f0000002a010248454c4c4f')
SAMPLE_OBJECT_EXPIRES = 1712271487


def reference_packet(command, payload=b""):
    """Spec-derived framing, independent of protocol.CreatePacket."""
    return struct.pack(
        "!L12sL4s", MAGIC, command, len(payload),
        hashlib.sha512(payload).digest()[:4]) + payload


# --------------------------------------------------------------------------- #
# Framing                                                                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("command, payload", [
    (b"ping", b""),
    (b"pong", b""),
    (b"verack", b""),
    (b"getdata", b"\x01" + b"\xab" * 32),
    (b"object", b"payload bytes"),
    (b"inv", b"\x02" + b"\x11" * 32 + b"\x22" * 32),
])
def test_create_packet_matches_spec_framing(command, payload):
    assert protocol.CreatePacket(command, payload) == \
        reference_packet(command, payload)


def test_create_packet_header_roundtrip():
    packet = protocol.CreatePacket(b"ping", b"xyz")
    magic, command, length, checksum = protocol.Header.unpack(
        packet[:protocol.Header.size])
    assert magic == MAGIC == protocol.get_magic()
    assert command == b"ping" + b"\x00" * 8
    assert length == 3
    assert checksum == hashlib.sha512(b"xyz").digest()[:4]


def test_assemble_addr_matches_upstream_sample():
    """Byte-identical to the py2-era upstream fixture (500 peers)."""
    packet = protocol.assembleAddrMessage([
        (1, protocol.Peer("127.0.0.1", 8444), 1626611891)
        for _ in range(500)
    ])
    assert packet[:protocol.Header.size] == \
        reference_packet(b"addr", SAMPLE_ADDR_DATA)[:protocol.Header.size]
    assert packet[protocol.Header.size:] == SAMPLE_ADDR_DATA


@pytest.mark.parametrize("host, expected_hex", [
    ("127.0.0.1", "00000000000000000000ffff7f000001"),
    ("191.168.1.1", "00000000000000000000ffffbfa80101"),
    ("1.1.1.1", "00000000000000000000ffff01010101"),
    ("0102:0304:0506:0708:090A:0B0C:0D0E:0F10",
     "0102030405060708090a0b0c0d0e0f10"),
    ("quzwelsuziwqgpt2.onion", "fd87d87eeb438533622e54ca2d033e7a"),
])
def test_encode_host_vectors(host, expected_hex):
    assert protocol.encodeHost(host) == unhexlify(expected_hex)


def test_decode_object_parameters_from_minode_sample():
    objectType, toStreamNumber, expiresTime = \
        protocol.decodeObjectParameters(SAMPLE_OBJECT_DATA)
    assert objectType == 42
    assert toStreamNumber == 2
    assert expiresTime == SAMPLE_OBJECT_EXPIRES


def test_assemble_version_message_structure():
    packet = protocol.assembleVersionMessage("127.0.0.1", 8444, [1])
    magic, command, length, checksum = protocol.Header.unpack(
        packet[:protocol.Header.size])
    payload = packet[protocol.Header.size:]
    assert magic == protocol.get_magic()
    assert command == b"version" + b"\x00" * 5
    assert length == len(payload)
    assert checksum == hashlib.sha512(payload).digest()[:4]
    assert struct.unpack(">L", payload[:4])[0] == 3  # protocol version
    assert b"/PyBitmessage:" in payload
    # The stream list is the tail: varint count 1, varint stream 1.
    assert payload.endswith(b"\x01\x01")


# --------------------------------------------------------------------------- #
# assembleErrorMessage                                                        #
# --------------------------------------------------------------------------- #
def test_assemble_error_message_with_bytes_args():
    packet = protocol.assembleErrorMessage(
        fatal=2, banTime=500, inventoryVector=b"\xaa" * 32,
        errorText=b"Too many connections")
    payload = packet[protocol.Header.size:]
    assert payload[0] == 2  # varint fatal
    assert payload[1] == 0xfd and payload[1:4] == b"\xfd\x01\xf4"  # 500
    assert payload[4] == 32
    assert payload[5:37] == b"\xaa" * 32
    assert payload[37] == 20
    assert payload[38:] == b"Too many connections"


def test_assemble_error_message_defaults():
    """The no-argument form must produce a valid empty error packet."""
    packet = protocol.assembleErrorMessage(errorText=b"time offset too big")
    payload = packet[protocol.Header.size:]
    assert payload[:3] == b"\x00\x00\x00"  # fatal 0, banTime 0, empty IV
    assert payload[3] == 19
    assert payload[4:] == b"time offset too big"


# --------------------------------------------------------------------------- #
# ackDataHasAValidHeader                                                      #
# --------------------------------------------------------------------------- #
def _valid_ackdata(payload=b"ack object payload"):
    return protocol.CreatePacket(b"object", payload)


def test_ackdata_valid_header_accepted():
    assert objectProcessor.ackDataHasAValidHeader(_valid_ackdata()) is True


def test_ackdata_wrong_command_rejected():
    """A non-object command passes every early check, then must fail."""
    assert objectProcessor.ackDataHasAValidHeader(
        protocol.CreatePacket(b"getdata", b"x")) is False


def test_ackdata_too_short_rejected():
    assert objectProcessor.ackDataHasAValidHeader(b"short") is False


def test_ackdata_wrong_magic_rejected():
    bad = bytearray(_valid_ackdata())
    bad[0] ^= 0xFF
    assert objectProcessor.ackDataHasAValidHeader(bytes(bad)) is False


def test_ackdata_length_mismatch_rejected():
    assert objectProcessor.ackDataHasAValidHeader(
        _valid_ackdata() + b"trailing") is False


def test_ackdata_bad_checksum_rejected():
    bad = bytearray(_valid_ackdata())
    bad[-1] ^= 0x01  # flip a payload byte; header checksum now stale
    assert objectProcessor.ackDataHasAValidHeader(bytes(bad)) is False


# --------------------------------------------------------------------------- #
# Message codecs                                                              #
# --------------------------------------------------------------------------- #
def test_encode_simple_produces_utf8_bytes_with_byte_length():
    """
    The wire needs bytes; the length must count bytes, not characters
    (they differ for the non-ASCII subject below).
    """
    encoded = MsgEncode(
        {"subject": "héllo", "body": "wörld"},
        BITMESSAGE_ENCODING_SIMPLE)
    expected = "Subject:héllo\nBody:wörld".encode("utf-8")
    assert encoded.data == expected
    assert encoded.length == len(expected)


def test_encode_simple_accepts_bytes_fields():
    """Bytes fields must encode as their *text*, never as a repr.

    The API base64-decodes subject and body into bytes and sqlite hands
    back whatever was stored, so MsgEncode is routinely called with bytes.
    ``'%s' % b'hello'`` yields ``"b'hello'"``, and a two-node soak over Tor
    confirmed the damage: the recipient's inbox showed the subject as
    ``b'soak-1786551914'``. The payload must be identical either way.
    """
    from_bytes = MsgEncode(
        {"subject": b"h\xc3\xa9llo", "body": b"w\xc3\xb6rld"},
        BITMESSAGE_ENCODING_SIMPLE)
    from_text = MsgEncode(
        {"subject": "héllo", "body": "wörld"}, BITMESSAGE_ENCODING_SIMPLE)
    assert from_bytes.data == from_text.data
    assert b"b'" not in from_bytes.data
    assert from_bytes.length == from_text.length


def test_encode_simple_bytes_roundtrip_through_decode():
    """What the recipient decodes is the text the sender supplied"""
    encoded = MsgEncode(
        {"subject": b"soak-1786551914", "body": b"hello over tor"},
        BITMESSAGE_ENCODING_SIMPLE)
    decoded = MsgDecode(BITMESSAGE_ENCODING_SIMPLE, encoded.data)
    assert decoded.subject == "soak-1786551914"
    assert decoded.body == "hello over tor"


def test_extended_encode_normalizes_bytes_fields():
    """msgpack would otherwise carry a bin field where peers expect text"""
    from_bytes = MsgEncode(
        {"subject": b"subj", "body": b"body"}, BITMESSAGE_ENCODING_EXTENDED)
    from_text = MsgEncode(
        {"subject": "subj", "body": "body"}, BITMESSAGE_ENCODING_EXTENDED)
    assert from_bytes.data == from_text.data
    decoded = MsgDecode(BITMESSAGE_ENCODING_EXTENDED, from_bytes.data)
    assert decoded.subject == "subj"
    assert decoded.body == "body"


def test_decode_simple_from_wire_bytes():
    """decodeSimple is fed decrypted wire *bytes*."""
    decoded = MsgDecode(
        BITMESSAGE_ENCODING_SIMPLE, b"Subject:hello\nBody:world")
    assert decoded.subject == "hello"
    assert decoded.body == "world"


def test_decode_simple_non_ascii_utf8():
    decoded = MsgDecode(
        BITMESSAGE_ENCODING_SIMPLE,
        "Subject:héllo\nBody:wörld".encode("utf-8"))
    assert decoded.subject == "héllo"
    assert decoded.body == "wörld"


def test_decode_trivial_from_wire_bytes():
    """TRIVIAL has no Subject header: the whole payload is the body."""
    decoded = MsgDecode(BITMESSAGE_ENCODING_TRIVIAL, b"just a body")
    assert decoded.subject == ""
    assert decoded.body == "just a body"


def test_extended_codec_roundtrip():
    message = {"subject": "extended subject", "body": "extended body"}
    encoded = MsgEncode(message, BITMESSAGE_ENCODING_EXTENDED)
    assert isinstance(encoded.data, bytes)
    decoded = MsgDecode(BITMESSAGE_ENCODING_EXTENDED, encoded.data)
    assert decoded.subject == "extended subject"
    assert decoded.body == "extended body"


def test_extended_codec_roundtrip_non_ascii():
    message = {"subject": "héllo ☃", "body": "wörld"}
    encoded = MsgEncode(message, BITMESSAGE_ENCODING_EXTENDED)
    decoded = MsgDecode(BITMESSAGE_ENCODING_EXTENDED, encoded.data)
    assert decoded.subject == message["subject"]
    assert decoded.body == message["body"]


def test_extended_decoder_zlib_bomb_capped():
    """A zlib bomb must raise DecompressionSizeException, not expand."""
    maxsize = config.safeGetInt("zlib", "maxsize")
    assert maxsize > 0
    bomb = zlib.compress(b"\x00" * (maxsize + 1000), 9)
    with pytest.raises(DecompressionSizeException):
        MsgDecode(BITMESSAGE_ENCODING_EXTENDED, bomb)
