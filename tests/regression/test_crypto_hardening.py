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


def test_ripemd160_error_not_masked_by_packaged_import_retry(monkeypatch):
    """
    Adversarial-review finding: highlevelcrypto's try/except dual-import
    (source layout vs pybitmessage package) used to catch fallback's
    deliberate ImportError and retry the packaged path, so the final error
    became "No module named 'pybitmessage'" -- burying the actionable
    "install pycryptodome" message. The retry must trigger only for
    genuinely absent modules (ModuleNotFoundError).
    """
    real_new = hashlib.new

    def no_ripemd(name, *args, **kwargs):
        if name == "ripemd160":
            raise ValueError("unsupported hash type ripemd160")
        return real_new(name, *args, **kwargs)

    saved_hlc = sys.modules.pop("highlevelcrypto")
    saved_fallback = sys.modules.pop("fallback")
    try:
        monkeypatch.setattr(hashlib, "new", no_ripemd)
        monkeypatch.setitem(sys.modules, "Crypto", None)
        monkeypatch.setitem(sys.modules, "Crypto.Hash", None)

        with pytest.raises(ImportError) as excinfo:
            importlib.import_module("highlevelcrypto")

        assert "pycryptodome" in str(excinfo.value)
        assert not isinstance(excinfo.value, ModuleNotFoundError)
    finally:
        # Put the pristine, already-initialized modules back so identity
        # is preserved for every other module that imported them.
        sys.modules.pop("highlevelcrypto", None)
        sys.modules.pop("fallback", None)
        sys.modules["highlevelcrypto"] = saved_hlc
        sys.modules["fallback"] = saved_fallback


def test_address_generator_survives_crypto_failure(monkeypatch):
    """
    Adversarial-review finding: a persistent crypto failure used to kill
    the addressGenerator thread for the life of the process, and every
    API handler (and the new-chan dialog) then blocked forever on
    ``apiAddressGeneratorReturnQueue``. The thread must survive a failed
    request and unblock waiters with an empty reply.
    """
    import queue as queue_mod

    import class_addressGenerator
    import helper_startup
    import queues
    import state

    helper_startup.loadConfig()  # ensure defaults exist in the sandbox
    assert state.shutdown == 0

    def broken_random_keys():
        raise RuntimeError("simulated persistent OpenSSL failure")

    monkeypatch.setattr(
        class_addressGenerator.highlevelcrypto,
        "random_keys", broken_random_keys)

    # Drain any stale replies, as the API handlers do before each request.
    while True:
        try:
            queues.apiAddressGeneratorReturnQueue.get(False)
        except queue_mod.Empty:
            break

    thread = class_addressGenerator.addressGenerator()
    thread.daemon = True
    thread.start()
    try:
        queues.addressGeneratorQueue.put((
            'createRandomAddress', 4, 1, 'hardening-test', 1, "", False))
        reply = queues.apiAddressGeneratorReturnQueue.get(timeout=15)
        assert reply == []
        assert thread.is_alive(), \
            "a failed request must not kill the addressGenerator thread"
    finally:
        queues.addressGeneratorQueue.put(('stopThread',))
        thread.join(timeout=15)
    assert not thread.is_alive()
