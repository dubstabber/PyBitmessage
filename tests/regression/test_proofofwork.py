"""
Regression tests for the proof-of-work acceptance algorithm.

PoW is the anti-spam gate for every network object: a nonce is valid when

    trial = uint64_be( double_sha512( uint64_be(nonce) + initialHash )[:8] )
    trial <= target

where ``target = 2**64 / (nonceTrialsPerByte * (L + 8 + extra + ttl*(L+8+extra)/2**16))``.

This file:

* verifies the *algorithm* directly against :func:`highlevelcrypto.double_sha512`
  -- this is the byte-exact check a receiving node performs, and it
  must not drift during the port; and
* imports the real ``proofofwork`` module and checks it against the reference
  (unblocked by the Phase-0 ``bmconfigparser`` fix; a failure is a regression).

It also pins a genuine Python 2->3 hazard that Phase 1 fixed: ``getTarget``
used ``/``, which was floor division in Py2 but true (float) division in Py3,
subtly changing the target.  The module now uses ``//`` to reproduce the Py2
integer targets exactly; see ``test_pow_golden_vectors`` for the full
cross-checked vector table.
"""
from struct import pack, unpack

import pytest

import highlevelcrypto


def _trial_value(nonce, initial_hash):
    """Byte-exact re-implementation of ``proofofwork.trial_value``."""
    digest = highlevelcrypto.double_sha512(pack(">Q", nonce) + initial_hash)
    return unpack(">Q", digest[:8])[0]


def _get_target(payload_len, ttl, trials_per_byte, extra_bytes):
    """Re-implementation of ``proofofwork.getTarget`` (Python 2 semantics)."""
    return 2 ** 64 // (
        trials_per_byte
        * (
            payload_len + 8 + extra_bytes
            + (ttl * (payload_len + 8 + extra_bytes)) // (2 ** 16)
        )
    )


# --------------------------------------------------------------------------- #
# The acceptance algorithm (what a receiving node checks)                     #
# --------------------------------------------------------------------------- #
def test_trial_value_is_deterministic():
    initial_hash = highlevelcrypto.double_sha512(b"object payload")
    assert _trial_value(42, initial_hash) == _trial_value(42, initial_hash)


def test_small_target_pow_can_be_solved_and_verified():
    """Solve a tiny-difficulty PoW and confirm the check accepts it."""
    initial_hash = highlevelcrypto.double_sha512(b"tiny difficulty object")
    # A generous target (most nonces pass) keeps the test fast but still
    # exercises the real solve+verify loop.
    target = 2 ** 60
    nonce = 0
    while _trial_value(nonce, initial_hash) > target:
        nonce += 1
        assert nonce < 10_000_000, "unexpectedly hard for this target"
    # Independently re-verify the winning nonce, as a peer would.
    assert _trial_value(nonce, initial_hash) <= target


def test_target_scales_inversely_with_difficulty():
    easy = _get_target(1000, 3600, trials_per_byte=1000, extra_bytes=1000)
    hard = _get_target(1000, 3600, trials_per_byte=2000, extra_bytes=1000)
    # Doubling the work-per-byte roughly halves the acceptance target.
    assert hard < easy
    assert easy / hard == pytest.approx(2.0, rel=0.02)


def test_target_shrinks_with_payload_length():
    small = _get_target(100, 3600, 1000, 1000)
    large = _get_target(100_000, 3600, 1000, 1000)
    assert large < small


def test_get_target_uses_python2_floor_semantics():
    """
    Pin the Python 2 -> 3 semantic fix in the target formula.

    ``getTarget`` computes ``... + (ttl * (...)) // (2 ** 16)``. Under Python 2
    the original ``/`` was *floor* division (both operands int); Python 3 true
    division would return a drifted float, changing the accepted target and
    thus what PoW peers consider valid. Phase 1 restored the floor.
    """
    # Operands where the inner division has a remainder (ttl not a multiple of
    # 2**16 relative to the length term).
    payload_len, ttl, tpb, extra = 1000, 100_000, 1000, 1000
    length_term = payload_len + 8 + extra  # 2008

    py3_inner = (ttl * length_term) / (2 ** 16)          # true division -> float
    py2_inner = (ttl * length_term) // (2 ** 16)         # floor division -> int
    assert py3_inner != py2_inner  # they genuinely differ here

    py2_target = 2 ** 64 // (tpb * (length_term + py2_inner))
    py3_target = 2 ** 64 / (tpb * (length_term + py3_inner))
    assert _get_target(payload_len, ttl, tpb, extra) == py2_target
    assert py2_target != py3_target  # the fix is observable on these operands


# --------------------------------------------------------------------------- #
# The real module (unblocked by the Phase-0 bmconfigparser fix)               #
# --------------------------------------------------------------------------- #
def test_real_proofofwork_module_matches_reference():
    import proofofwork  # noqa: PLC0415 - intentionally deferred

    initial_hash = highlevelcrypto.double_sha512(b"module parity check")
    assert proofofwork.trial_value(7, initial_hash) == _trial_value(7, initial_hash)
    assert proofofwork.getTarget(1000, 100_000, 1000, 1000) == \
        _get_target(1000, 100_000, 1000, 1000)


def test_shutdown_interrupt_uses_dedicated_exception():
    """
    A PoW interrupt must raise ``PoWInterrupted``, never ``StopIteration``:
    PEP 479 converts a stray ``StopIteration`` inside any generator into a
    ``RuntimeError``, and iterator machinery can swallow it as loop
    exhaustion.
    """
    import proofofwork  # noqa: PLC0415 - intentionally deferred
    import state  # noqa: PLC0415

    assert not issubclass(proofofwork.PoWInterrupted, StopIteration)

    initial_hash = highlevelcrypto.double_sha512(b"interrupt check")
    old_shutdown = state.shutdown
    state.shutdown = 1
    try:
        with pytest.raises(proofofwork.PoWInterrupted):
            proofofwork._doSafePoW(2 ** 60, initial_hash)
        with pytest.raises(proofofwork.PoWInterrupted):
            proofofwork.run(2 ** 60, initial_hash)
    finally:
        state.shutdown = old_shutdown
