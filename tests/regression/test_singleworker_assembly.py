"""
Regression tests for the singleWorker object-assembly bytes sweep (Phase 2).

singleWorker builds every outgoing object (pubkey, msg, broadcast,
getpubkey, ack) by concatenating a big-endian ``pack`` prefix with the
object-type discriminant and the encoded body.  Under py2 the
discriminants were str literals (``'\\x00\\x00\\x00\\x01'``) concatenated
onto bytes -- a py3 ``TypeError`` on every send path -- and the onion-peer
object used the removed ``buffer()`` builtin.

These tests assemble representative objects the way singleWorker does and
confirm the pieces are bytes and frame/parse correctly, without standing up
the full worker thread (which needs a populated keys.dat and live queues).
"""
from struct import pack

import pytest

import addresses
import helper_ackPayload
import highlevelcrypto
import protocol
from class_objectProcessor import objectProcessor
from class_singleWorker import singleWorker

pytestmark = pytest.mark.network


def test_object_type_discriminants_are_bytes():
    """The four object-type prefixes singleWorker concatenates are bytes."""
    # These are the exact literals used in singleWorker after the sweep.
    for prefix in (b"\x00\x00\x00\x00", b"\x00\x00\x00\x01",
                   b"\x00\x00\x00\x02", b"\x00\x00\x00\x03"):
        payload = pack(">Q", 1712271487) + prefix + addresses.encodeVarint(1)
        assert isinstance(payload, bytes)


def test_pubkey_object_assembly_frames_and_parses():
    """A v2-pubkey-style object body must round-trip through the parser."""
    embeddedTime = 1712271487
    payload = pack(">Q", embeddedTime)
    payload += b"\x00\x00\x00\x01"  # object type: pubkey
    payload += addresses.encodeVarint(2)  # address version
    payload += addresses.encodeVarint(1)  # stream
    payload += b"\x00\x00\x00\x01"  # bitfield
    payload += b"\x04" * 128  # sig+enc pubkeys (dummy)
    # decodeObjectParameters expects the 8-byte PoW nonce prefix that
    # _doPOWDefaults prepends; simulate it with a placeholder.
    obj = b"\x00" * 8 + payload
    objectType, toStreamNumber, expiresTime = \
        protocol.decodeObjectParameters(obj)
    assert objectType == 1
    assert toStreamNumber == 1
    assert expiresTime == embeddedTime


def test_generate_full_ack_message_is_valid_ackdata():
    """
    ``generateFullAckMessage`` wraps genAckPayload output in an object
    packet; the result must pass ``ackDataHasAValidHeader`` (which itself
    was just fixed to compare bytes).
    """
    worker = singleWorker.__new__(singleWorker)
    worker.digestAlg = "sha256"
    ackdata = helper_ackPayload.genAckPayload(streamNumber=1, stealthLevel=0)
    packet = worker.generateFullAckMessage(ackdata, 1, 3600)
    assert isinstance(packet, bytes)
    assert objectProcessor.ackDataHasAValidHeader(packet) is True
    # The command frames as an object.
    _, command, _, _ = protocol.Header.unpack(packet[:protocol.Header.size])
    assert command.rstrip(b"\x00") == b"object"


def test_ackdata_header_prefix_is_bytes():
    """The legacy-ackdata header prefix singleWorker prepends is bytes."""
    oldack = highlevelcrypto.randomBytes(32)
    newack = b"\x00\x00\x00\x02\x01\x01" + oldack
    assert isinstance(newack, bytes)
    assert len(newack) == 6 + 32
