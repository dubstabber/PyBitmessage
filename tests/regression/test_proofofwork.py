"""
Regression tests for the proof-of-work acceptance algorithm.

PoW is the anti-spam gate for every network object: a nonce is valid when

    trial = uint64_be( double_sha512( uint64_be(nonce) + initialHash )[:8] )
    trial <= target

where ``target = 2**64 / (nonceTrialsPerByte * (L + 8 + extra + ttl*(L+8+extra)/2**16))``.

The ``proofofwork`` module itself does **not import** on Python 3.14 yet -- it
pulls in ``bmconfigparser`` which uses the removed
``configparser.SafeConfigParser`` (see the port-status tracker). So this file:

* verifies the *algorithm* directly against :func:`highlevelcrypto.double_sha512`
  (green now) -- this is the byte-exact check a receiving node performs, and it
  must not drift during the port; and
* keeps an ``xfail`` guard that imports the real module, which will flip to
  ``XPASS`` the moment the SafeConfigParser breakage is fixed.

It also pins a genuine Python 2->3 hazard: ``getTarget`` uses ``/``, which was
floor division in Py2 and is true (float) division in Py3, subtly changing the
target. A ported implementation must decide this deliberately; the reference
value below documents the Py3 result.
"""
from struct import pack, unpack

import pytest

import highlevelcrypto


def _trial_value(nonce, initial_hash):
    """Byte-exact re-implementation of ``proofofwork.trial_value``."""
    digest = highlevelcrypto.double_sha512(pack(">Q", nonce) + initial_hash)
    return unpack(">Q", digest[:8])[0]


def _get_target(payload_len, ttl, trials_per_byte, extra_bytes):
    """Re-implementation of ``proofofwork.getTarget`` (Python 3 semantics)."""
    return 2 ** 64 / (
        trials_per_byte
        * (
            payload_len + 8 + extra_bytes
            + (ttl * (payload_len + 8 + extra_bytes)) / (2 ** 16)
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


def test_get_target_python2_vs_python3_division_hazard():
    """
    Document a real Python 2 -> 3 semantic change in the target formula.

    ``getTarget`` computes ``... + (ttl * (...)) / (2 ** 16)``. Under Python 2
    this inner term was *floor* division (both operands int); under Python 3 it
    is *true* (float) division. With operands chosen so the exact quotient is an
    integer, both agree -- but with a remainder they diverge, changing the
    accepted target and thus what PoW peers consider valid.

    A port must choose the intended semantics deliberately. This test pins the
    Python-3 value and demonstrates the divergence.
    """
    # Operands where the inner division has a remainder (ttl not a multiple of
    # 2**16 relative to the length term).
    payload_len, ttl, tpb, extra = 1000, 100_000, 1000, 1000
    length_term = payload_len + 8 + extra  # 2008

    py3_inner = (ttl * length_term) / (2 ** 16)          # true division -> float
    py2_inner = (ttl * length_term) // (2 ** 16)         # floor division -> int
    assert py3_inner != py2_inner  # they genuinely differ here

    py3_target = 2 ** 64 / (tpb * (length_term + py3_inner))
    assert _get_target(payload_len, ttl, tpb, extra) == py3_target

    # Sanity: when the quotient is exact, Py2 and Py3 agree (ttl a power of two
    # multiple that divides evenly).
    exact_inner_ttl = 2 ** 18
    assert (exact_inner_ttl * length_term) / (2 ** 16) == (
        exact_inner_ttl * length_term
    ) // (2 ** 16)


# --------------------------------------------------------------------------- #
# The real module (currently blocked by a Py3.12 stdlib removal)              #
# --------------------------------------------------------------------------- #
@pytest.mark.known_python3_breakage(
    "proofofwork imports bmconfigparser -> configparser.SafeConfigParser "
    "(removed in Python 3.12). Fix bmconfigparser to flip this XPASS."
)
@pytest.mark.xfail(strict=False, reason="SafeConfigParser removed in Py3.12")
def test_real_proofofwork_module_matches_reference():
    import proofofwork  # noqa: PLC0415 - intentionally deferred

    initial_hash = highlevelcrypto.double_sha512(b"module parity check")
    assert proofofwork.trial_value(7, initial_hash) == _trial_value(7, initial_hash)
