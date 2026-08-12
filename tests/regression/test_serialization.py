"""
Regression tests for message-payload serialization.

Bitmessage encodes message bodies with msgpack (``helper_msgcoding``).
Until Phase 3 the import chain was ``msgpack`` -> external ``umsgpack`` ->
vendored ``src/fallback/umsgpack/`` (pure python, and broken on 3.10+ by the
``collections.Hashable`` removal). Phase 3 made ``msgpack>=1.0`` a hard
dependency and deleted both fallbacks, so what's pinned here is:

* the **primary** msgpack path round-trips; and
* the fallback chain is **gone**: the vendored package no longer exists and
  ``helper_msgcoding`` refuses to import without real msgpack instead of
  silently degrading to an unmaintained unpacker.
"""
import importlib.util
import os

import msgpack


# --------------------------------------------------------------------------- #
# Primary serializer (what actually runs when msgpack is installed)           #
# --------------------------------------------------------------------------- #
def test_msgpack_roundtrip_basic_types():
    obj = {"list": [1, 2, 3], "str": "hello", "none": None, "big": 2 ** 63 - 1}
    packed = msgpack.packb(obj)
    assert isinstance(packed, bytes)
    unpacked = msgpack.unpackb(packed, raw=False, strict_map_key=False)
    assert unpacked == obj


def test_msgpack_preserves_bytes_vs_str():
    """Bytes and text must survive as distinct types across the wire."""
    packed = msgpack.packb({"b": b"\x00\x01\x02", "s": "text"}, use_bin_type=True)
    unpacked = msgpack.unpackb(packed, raw=False, strict_map_key=False)
    assert unpacked["b"] == b"\x00\x01\x02"
    assert unpacked["s"] == "text"
    assert isinstance(unpacked["b"], bytes)
    assert isinstance(unpacked["s"], str)


# --------------------------------------------------------------------------- #
# Fallback chain removed in Phase 3 (msgpack is a hard dependency now)        #
# --------------------------------------------------------------------------- #
def test_vendored_umsgpack_is_gone():
    """The vendored copy (broken since Py3.10) must not resurface."""
    assert importlib.util.find_spec('fallback.umsgpack') is None
    import fallback
    vendored = os.path.join(os.path.dirname(fallback.__file__), 'umsgpack')
    assert not os.path.exists(vendored)


def test_helper_msgcoding_uses_real_msgpack():
    """helper_msgcoding must bind the maintained C msgpack, not a shim."""
    import helper_msgcoding
    assert helper_msgcoding.msgpack is msgpack


def test_msgpack_version_floor():
    """Phase 3 declares msgpack>=1.0; loads(unicode_errors=...) needs it."""
    assert msgpack.version >= (1, 0)
