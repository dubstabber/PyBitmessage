"""
Regression tests for the Phase 1 failure-mode hardening in
:mod:`highlevelcrypto` and :mod:`fallback`.

These pin *error behavior*, not happy paths: a persistent OpenSSL failure
must raise instead of busy-hanging, ``verify`` must stay fail-closed without
swallowing interpreter-exit exceptions, and a missing RIPEMD160 backend must
abort at import time instead of detonating later inside address generation.
"""
import hashlib
import importlib
import sys
from binascii import hexlify

import pytest

import highlevelcrypto

pytestmark = pytest.mark.crypto


def test_pointmult_bounded_retry_raises_on_persistent_failure(monkeypatch):
    """A broken OpenSSL binding must raise, not busy-loop forever."""
    from pyelliptic.openssl import OpenSSL

    attempts = []

    def broken(*_args):
        attempts.append(1)
        raise MemoryError("simulated persistent OpenSSL failure")

    monkeypatch.setattr(OpenSSL, "EC_KEY_new_by_curve_name", broken)
    monkeypatch.setattr("time.sleep", lambda _s: None)  # keep the test fast

    with pytest.raises(RuntimeError, match="pointMult failed"):
        highlevelcrypto.pointMult(b"\x01" * 32)
    assert len(attempts) == 10  # the retry loop is bounded


def test_verify_fail_closed_on_malformed_inputs():
    """Garbage keys/signatures yield False, never an exception."""
    assert highlevelcrypto.verify(b"msg", b"not-a-der-sig", b"deadbeef") is False
    assert highlevelcrypto.verify(
        b"msg", b"sig", hexlify(b"junk"), "sha256") is False


def test_verify_propagates_keyboard_interrupt(monkeypatch):
    """The old bare except turned Ctrl-C during verification into False."""
    def boom(_pubkey):
        raise KeyboardInterrupt

    monkeypatch.setattr(highlevelcrypto, "makePubCryptor", boom)
    with pytest.raises(KeyboardInterrupt):
        highlevelcrypto.verify(b"m", b"s", b"pk", "sha256")


def test_missing_ripemd160_backend_fails_loudly_at_import(monkeypatch):
    """No hashlib ripemd160 + no pycryptodome must be an immediate error."""
    import fallback

    real_new = hashlib.new

    def no_ripemd(name, *args, **kwargs):
        if name == "ripemd160":
            raise ValueError("unsupported hash type ripemd160")
        return real_new(name, *args, **kwargs)

    monkeypatch.setattr(hashlib, "new", no_ripemd)
    # Block the pycryptodome fallback import.
    monkeypatch.setitem(sys.modules, "Crypto", None)
    monkeypatch.setitem(sys.modules, "Crypto.Hash", None)

    with pytest.raises(ImportError, match="RIPEMD160"):
        importlib.reload(fallback)

    # Restore a pristine module for the rest of the suite.
    monkeypatch.undo()
    importlib.reload(fallback)
    assert fallback.RIPEMD160Hash(b"abc").digest()
