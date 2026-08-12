"""
Regression tests for message-payload serialization.

Bitmessage encodes message bodies with msgpack (``helper_msgcoding``). At import
time it prefers the C ``msgpack`` package, then an external ``umsgpack``, and
finally the vendored pure-python fallback in ``src/fallback/umsgpack/``.

Two things are pinned here:

* the **primary** msgpack path round-trips (green now); and
* the **vendored fallback is currently broken** on Python 3.10+ because
  ``umsgpack.py`` calls ``collections.Hashable`` (moved to
  ``collections.abc`` in 3.3, removed from ``collections`` in 3.10). packb()
  works; unpackb() of a map raises. That is captured as a known breakage so the
  port is reminded to patch the vendored copy (or drop it in favor of the
  maintained ``msgpack``).
"""
import pytest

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
# Vendored fallback (shipped, currently broken on Py3.10+)                     #
# --------------------------------------------------------------------------- #
def _fallback():
    from fallback.umsgpack import umsgpack

    return umsgpack


def test_fallback_umsgpack_packs():
    """The pack direction still works; only unpack of maps is broken."""
    umsgpack = _fallback()
    packed = umsgpack.packb({"k": [1, 2, 3]})
    assert isinstance(packed, (bytes, bytearray))
    assert len(packed) > 0


@pytest.mark.known_python3_breakage(
    "fallback/umsgpack/umsgpack.py uses collections.Hashable (removed in "
    "Python 3.10). unpackb() of a map raises AttributeError. Patch to "
    "collections.abc.Hashable, or drop the vendored copy for maintained msgpack."
)
@pytest.mark.xfail(strict=False, reason="collections.Hashable removed in Py3.10")
def test_fallback_umsgpack_unpacks_map():
    umsgpack = _fallback()
    obj = {"k": [1, 2, 3], "s": "hi"}
    assert umsgpack.unpackb(umsgpack.packb(obj)) == obj
