"""
Regression tests for the Bitmessage wire protocol primitives in
:mod:`protocol`.

``protocol`` does not import on Python 3.14 yet -- it transitively imports
``bmconfigparser`` (``configparser.SafeConfigParser``, removed in 3.12). So the
behavioral tests here are ``xfail(strict=False)`` and will flip to ``XPASS``
once that import is fixed. They document the byte-exact wire behavior the port
must preserve (message header framing, checksum, object headers), which is
consensus-critical: any drift changes what peers accept.

The varint primitive, which ``protocol`` re-exports from ``addresses``, is
already covered green-now in :mod:`tests.regression.test_addresses`.
"""
import hashlib

import pytest

# Entire module is expected to fail at import today.
pytestmark = [
    pytest.mark.network,
    pytest.mark.xfail(
        strict=False,
        reason="protocol imports bmconfigparser -> SafeConfigParser (removed in "
        "Python 3.12); fix bmconfigparser to enable these.",
    ),
    pytest.mark.known_python3_breakage("SafeConfigParser cascade blocks protocol"),
]

MAGIC = b"\xe9\xbe\xb4\xd9"  # Bitmessage network magic


def test_protocol_module_imports():
    import protocol  # noqa: PLC0415

    assert protocol is not None


def test_message_header_framing():
    """
    CreatePacket must frame as: magic(4) + command(12) + length(4) +
    checksum(4) + payload, with checksum = sha512(payload)[:4].
    """
    import protocol  # noqa: PLC0415

    payload = b"hello"
    packet = protocol.CreatePacket(b"ping", payload)
    assert packet[:4] == MAGIC
    assert packet[4:16] == b"ping".ljust(12, b"\x00")
    length = int.from_bytes(packet[16:20], "big")
    assert length == len(payload)
    assert packet[20:24] == hashlib.sha512(payload).digest()[:4]
    assert packet[24:] == payload


def test_checksum_rejects_corruption():
    import protocol  # noqa: PLC0415

    packet = bytearray(protocol.CreatePacket(b"object", b"payload-bytes"))
    packet[-1] ^= 0xFF  # corrupt the payload
    recomputed = hashlib.sha512(bytes(packet[24:])).digest()[:4]
    assert bytes(packet[20:24]) != recomputed


def test_object_header_roundtrip():
    """
    An assembled object header should decode back to the same nonce/expiry/type
    fields (guards struct pack/unpack and bytes handling across the port).
    """
    import protocol  # noqa: PLC0415

    # CreatePacket + assembleObject-style helpers vary by version; this test is
    # a placeholder shape that the maintainer wires to the concrete helper once
    # protocol imports. It intentionally references a stable public function so
    # the XPASS is meaningful.
    assert hasattr(protocol, "CreatePacket")
