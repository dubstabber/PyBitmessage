"""
Regression tests for the vendored :mod:`pyelliptic` ECC layer and, importantly,
a *documented* environment limitation discovered during the port.

Key finding locked in here:

* ``ECC(curve='secp256k1')`` -- the curve Bitmessage uses -- works fine on
  OpenSSL 3.x. Sign/verify and ECIES round-trip.

* ``ECC()`` with pyelliptic's **default** ``curve='sect283r1'`` FAILS on a
  stock OpenSSL 3.x build, because distributions (Fedora/Nobara, Debian, ...)
  compile OpenSSL 3 without the binary-field (GF2m ``sect*``/``B-*``/``K-*``)
  curves. ``EC_KEY_generate_key`` returns an error for those NIDs.

  This is a latent trap: any code (or future test) that constructs a bare
  ``pyelliptic.ECC()`` will crash at runtime even though Bitmessage's own
  crypto is unaffected. The test below pins that behavior so the maintainer is
  told immediately if the environment (or a pyelliptic default change) alters
  it.
"""
import pytest

import pyelliptic
from pyelliptic.openssl import OpenSSL

pytestmark = pytest.mark.crypto


def _binary_curve_supported(curve="sect283r1"):
    """Best-effort probe: can OpenSSL generate a key on *curve*?"""
    try:
        pyelliptic.ECC(curve=curve)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# The curve Bitmessage actually uses                                          #
# --------------------------------------------------------------------------- #
def test_secp256k1_sign_verify_roundtrip():
    alice = pyelliptic.ECC(curve="secp256k1")
    sig = alice.sign(b"message under signature")
    assert alice.verify(sig, b"message under signature")
    assert not alice.verify(sig, b"different message")


def test_secp256k1_ecies_roundtrip():
    alice = pyelliptic.ECC(curve="secp256k1")
    bob = pyelliptic.ECC(curve="secp256k1")
    ciphertext = alice.encrypt(b"secret", bob.get_pubkey())
    assert bob.decrypt(ciphertext) == b"secret"


def test_secp256k1_nid_is_714():
    """Guard against an OpenSSL header/NID drift for the curve we rely on."""
    assert OpenSSL.get_curve("secp256k1") == 714


# --------------------------------------------------------------------------- #
# The environment limitation we are pinning                                   #
# --------------------------------------------------------------------------- #
def test_default_binary_curve_unsupported_on_modern_openssl():
    """
    Document that pyelliptic's default ``sect283r1`` is unusable here.

    If this ever starts passing (an OpenSSL build *with* GF2m curves), the
    XPASS is a helpful signal -- but Bitmessage should still be pinned to
    secp256k1 explicitly and never rely on the pyelliptic default.
    """
    if _binary_curve_supported("sect283r1"):
        pytest.skip(
            "This OpenSSL build supports GF2m binary curves; the trap does not "
            "apply here. Bitmessage should still pin secp256k1 explicitly."
        )
    with pytest.raises(Exception) as excinfo:
        pyelliptic.ECC()  # defaults to curve='sect283r1'
    assert "EC_KEY_generate_key" in str(excinfo.value)


def test_ec_binding_symbols_present():
    """The low-level EC symbols the wrapper relies on must resolve.

    OpenSSL 3.x *deprecated* (but did not remove) the low-level EC_KEY API, so
    these still bind today. This test is an early-warning tripwire for the day
    a future OpenSSL removes them and the ctypes wrapper needs an EVP rewrite.
    """
    for symbol in (
        "EC_KEY_new_by_curve_name",
        "EC_KEY_generate_key",
        "EC_POINT_new",
        "EC_POINT_mul",
        "ECDSA_sign",
        "ECDSA_verify",
    ):
        assert hasattr(OpenSSL, symbol), f"missing OpenSSL binding: {symbol}"
