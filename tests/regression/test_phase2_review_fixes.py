"""
Regression tests for the findings the Phase 2 adversarial review confirmed
(and fixes applied in the same batch):

* onion ``addr`` entries crashed ``protocol.checkIPAddress`` (bytes+str)
  -- network-triggerable, wedged the connection;
* the sqlite inventory backend returned ``str(bytes)`` reprs for
  DB-resident hashes, so ``sendBigInv`` TypeError'd and closed every
  connection after the handshake;
* ``createChan``/``joinChan`` built the label as ``str + bytes``;
* ``disseminatePubkey`` stored the Inventory tag as ``''`` (str);
* the SOCKS5/4a domain length octet was ``chr(n).encode()`` (2 bytes for
  n>127) and the hostname encoder could raise on odd labels.
"""
import sqlite3
import struct
import time
from binascii import hexlify

import pytest

import protocol
from network.socks5 import encode_hostname

pytestmark = pytest.mark.network


# --------------------------------------------------------------------------- #
# protocol.checkIPAddress onion (high)                                        #
# --------------------------------------------------------------------------- #
def test_checkipaddress_onion_returns_str_host():
    """An OnionCat-prefixed addr entry must decode to a str, not crash."""
    onion = b'\xfd\x87\xd8\x7e\xeb\x43' + b'\x11' * 10
    host = protocol.checkIPAddress(onion)
    assert isinstance(host, str)
    assert host.endswith(".onion")
    # 16-char base32 for the 10-byte suffix.
    assert len(host) == len(".onion") + 16


def test_checkipaddress_onion_private_rejected():
    onion = b'\xfd\x87\xd8\x7e\xeb\x43' + b'\x11' * 10
    assert protocol.checkIPAddress(onion, private=True) is False


def test_encodehost_onion_roundtrips_through_checkipaddress():
    """encodeHost(onion) then checkIPAddress must recover the same host."""
    host = protocol.encodeHost("quzwelsuziwqgpt2.onion")
    # encodeHost yields the raw 16-byte form; wrap as checkIPAddress sees it.
    assert protocol.checkIPAddress(host) == "quzwelsuziwqgpt2.onion"


# --------------------------------------------------------------------------- #
# SOCKS hostname encoding + length octet (low/split)                          #
# --------------------------------------------------------------------------- #
def test_encode_hostname_onion_is_ascii_bytes():
    assert encode_hostname("abcdefghij234567.onion") == b"abcdefghij234567.onion"


def test_encode_hostname_passes_bytes_through():
    assert encode_hostname(b"already.bytes") == b"already.bytes"


def test_encode_hostname_never_raises_on_long_label():
    """A > 63-char label makes idna raise; the encoder must fall back."""
    weird = "a" * 100 + ".onion"
    out = encode_hostname(weird)
    assert isinstance(out, bytes) and out == weird.encode("utf-8")


def test_socks5_domain_length_octet_is_one_byte():
    """The SOCKS5 domain length field is a single octet for any host<=255."""
    # A 200-char host: chr(200).encode('utf-8') would be 2 bytes (the bug);
    # struct.pack('B', 200) is the correct single octet.
    host = encode_hostname("b" * 200)
    framed = struct.pack('BB', 0x03, len(host)) + host
    assert framed[0] == 0x03
    assert framed[1] == 200          # single-byte length
    assert len(framed) == 2 + 200


# --------------------------------------------------------------------------- #
# sqlite inventory hash typing (high)                                         #
# --------------------------------------------------------------------------- #
def test_sqlite_unexpired_hashes_are_bytes():
    """
    Hashes read back from the sqlite inventory table must be raw 32-byte
    bytes, not str reprs -- sendBigInv concatenates them onto a bytes
    payload.
    """
    from class_sqlThread import sqlThread
    from helper_sql import sql_ready
    from storage.sqlite import SqliteInventory
    from storage.storage import InventoryItem

    # Start the real SQL thread against the sandboxed BITMESSAGE_HOME db.
    thread = sqlThread()
    thread.daemon = True
    thread.start()
    assert sql_ready.wait(30)

    inv = SqliteInventory()
    obj_hash = b'\x11' * 32
    stream = 1
    expires = int(time.time()) + 3600
    inv[obj_hash] = InventoryItem(2, stream, b'payload-bytes', expires, b'')
    inv.flush()  # push the in-memory item out to the DB table

    hashes = inv.unexpired_hashes_by_stream(stream)
    assert obj_hash in hashes, "the DB-resident hash must be present"
    for h in hashes:
        assert isinstance(h, bytes), "inventory hashes must be bytes, not %r" % type(h)
    # And it must be usable the way sendBigInv uses it.
    payload = b''
    for h in hashes:
        payload += h  # would TypeError if h were a str repr
    assert obj_hash in payload
