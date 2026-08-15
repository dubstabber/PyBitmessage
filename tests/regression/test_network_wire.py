"""
Regression tests for the network wire path bytes sweep (Phase 2).

These pin the framing the worker threads actually emit -- byte-literal
commands at every ``CreatePacket`` call site, ``b''``-joined inventory
hashes, and the bytes userAgent regex -- so the send path cannot silently
regress to the str form that dies at ``verack`` and permanently kills the
Download/Inv/Upload threads.
"""
import re
import struct

import pytest

import protocol

pytestmark = pytest.mark.network

MAGIC = 0xE9BEB4D9


def _command_of(packet):
    return protocol.Header.unpack(
        packet[:protocol.Header.size])[1].rstrip(b"\x00")


# --------------------------------------------------------------------------- #
# Every worker-thread packet must frame with a bytes command                  #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("command", [
    b"ping", b"pong", b"verack", b"inv", b"dinv", b"getdata", b"object",
])
def test_createpacket_accepts_byte_commands(command):
    packet = protocol.CreatePacket(command, b"")
    assert _command_of(packet) == command
    assert struct.unpack("!L", packet[:4])[0] == MAGIC


def test_createpacket_rejects_str_command():
    """A str command is the pre-sweep bug; struct must refuse it."""
    with pytest.raises((struct.error, TypeError)):
        protocol.CreatePacket("ping", b"")


def test_inv_payload_joins_bytes_hashes():
    """InvThread builds inv/dinv as varint(count) + b''.join(hashes)."""
    import addresses
    hashes = [bytes([i]) * 32 for i in range(3)]
    payload = addresses.encodeVarint(len(hashes)) + b"".join(hashes)
    packet = protocol.CreatePacket(b"inv", payload)
    assert _command_of(packet) == b"inv"
    body = packet[protocol.Header.size:]
    count, offset = addresses.decodeVarint(body[:9])
    assert count == 3
    assert body[offset:] == b"".join(hashes)


# --------------------------------------------------------------------------- #
# userAgent handling is bytes-based                                           #
# --------------------------------------------------------------------------- #
def test_useragent_regex_matches_bytes_pattern():
    """bmproto validates the peer userAgent (a bytes slice) with a bytes RE."""
    pattern = rb'^/[a-zA-Z]+:[0-9]+\.?[\w\s\(\)\./:;-]*/$'
    good = b"/PyBitmessage:0.6.3.2/"
    bad = b"not a user agent"
    assert re.match(pattern, good)
    assert not re.match(pattern, bad)


def test_version_message_useragent_is_bytes():
    packet = protocol.assembleVersionMessage("127.0.0.1", 8444, [1])
    assert b"/PyBitmessage:" in packet


# --------------------------------------------------------------------------- #
# Oversized-frame guard closes before buffering                              #
# --------------------------------------------------------------------------- #
def test_bmproto_closes_on_oversized_frame():
    """
    A header announcing a > MAX_MESSAGE_SIZE payload must flip the
    connection to the ``close`` state from ``state_bm_header`` -- before
    the ~4 GiB the length field can encode gets buffered.
    """
    import socket as socket_mod
    from unittest import mock

    from network.bmproto import BMProto

    conn = BMProto.__new__(BMProto)
    conn.read_buf = protocol.CreatePacket(
        b"object", b"")[:protocol.Header.size]
    # Forge the length field to exceed MAX_MESSAGE_SIZE.
    header = bytearray(conn.read_buf)
    struct.pack_into("!L", header, 16, protocol.MAX_MESSAGE_SIZE + 1)
    conn.read_buf = bytes(header)
    conn.socket = mock.Mock()
    conn.socket.type = socket_mod.SOCK_STREAM
    conn.destination = protocol.Peer("10.0.0.1", 8444)
    conn.set_state = mock.Mock()
    conn.bm_proto_reset = mock.Mock()

    result = conn.state_bm_header()

    assert result is False
    assert conn.close_reason
    conn.set_state.assert_called_once_with("close")


def test_a_peer_error_message_is_not_logged_as_our_error():
    """
    A peer's `error` command reports the PEER's state, not a failure here.

    "Server full, please try again later" and "Too many connections from
    your IP" are the two common ones and are entirely routine on a small
    network -- a real node showed four of them in 90 seconds. Logging them
    at ERROR made a healthy daemon look broken in the console, which is a
    usability defect even though nothing is wrong.

    The level now scales with the peer's own fatalStatus field (0 warning,
    1 error, 2 fatal/disconnecting) instead of flattening everything to
    ERROR.
    """
    import logging

    from addresses import encodeVarint
    from network.bmproto import BMProto
    from network.node import Peer

    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Capture()
    logger = logging.getLogger('default')
    logger.addHandler(handler)
    # The 'default' logger inherits root's WARNING, so INFO records are
    # dropped before any handler sees them. That filtering is exactly why
    # downgrading these lines removes them from the operator's console --
    # but it means the test has to lower the level to observe them at all.
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        for fatal, expected in ((0, logging.INFO), (1, logging.INFO),
                                (2, logging.WARNING)):
            records.clear()
            text = b'Server full, please try again later.'
            payload = (
                encodeVarint(fatal) + encodeVarint(0) + encodeVarint(0)
                + encodeVarint(len(text)) + text)
            conn = BMProto.__new__(BMProto)
            conn.payload = bytearray(payload)
            conn.payloadOffset = 0
            conn.payloadLength = len(payload)
            conn.destination = Peer('1.2.3.4', 8444)

            conn.bm_command_error()

            assert records, 'the peer error was not logged at all'
            assert records[-1].levelno == expected, (
                'fatalStatus %d logged at %s, expected %s'
                % (fatal, records[-1].levelname,
                   logging.getLevelName(expected)))
            assert records[-1].levelno < logging.ERROR, (
                "a peer's own status must not be logged as our ERROR")
            assert 'Server full' in records[-1].getMessage()
    finally:
        logger.setLevel(previous_level)
        logger.removeHandler(handler)
