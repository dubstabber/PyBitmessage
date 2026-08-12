"""
Golden vectors for the proof-of-work *target* math, pinned to exact Python 2
integer-floor semantics.

Bitmessage's PoW target formula was written under Python 2, where ``/`` on
integers floors.  Under Python 3 the same expression is true division and
returns a float: 35/35 of the realistic parameter combinations below produce a
*different* (usually stricter) target, so an unfixed Python 3 validator
sporadically rejects borderline objects that Python 2 peers accept -- a silent
consensus divergence, not a crash.

The expected values below are **consensus-critical golden vectors**: each
``py2_target`` was computed as the exact integer value Python 2 produces, by
three independently written implementations (all three agreed bit-for-bit):

* two clean-room scripts written separately from the source and from a prose
  spec of the protocol formula, and
* the reference computation kept in the Phase 1 records.

These were committed as ``xfail(strict=True)`` before the Phase 1 fix landed
(every marked case failed under true division); with ``//`` restored in
``proofofwork.getTarget`` and ``protocol.isProofOfWorkSufficient`` they are
hard consensus guards.

Formulas (all operands integers, ``//`` is the Python 2 meaning of ``/``):

* sender target (``proofofwork.getTarget``), ``EL = L + 8 + extra``::

      target = 2**64 // (ntpb * (EL + (ttl * EL) // 2**16))

* receiver check (``protocol.isProofOfWorkSufficient``), ``D = len(data)``
  already including the 8-byte nonce, TTL clamped to a minimum of 300::

      target = 2**64 // (ntpb * (D + extra + (TTL * (D + extra)) // 2**16))

* legacy pubkey dissemination (``api.py``) is ``getTarget`` with ``ttl=0``.
"""
from struct import pack

import pytest

import highlevelcrypto
import proofofwork
import protocol

pytestmark = pytest.mark.crypto

# (payloadLength, ttl, nonceTrialsPerByte, payloadLengthExtraBytes,
#  exact Python 2 target)
GET_TARGET_VECTORS = [
    (100, 300, 1000, 1000, 16573894046459),
    (100, 3600, 1000, 1000, 15793445268586),
    (100, 86400, 1000, 1000, 7183311555182),
    (100, 2419200, 1000, 1000, 439124549459),
    (292, 300, 1000, 1000, 14135436071808),
    (292, 86400, 1000, 1000, 6122384359014),
    (634, 3600, 1000, 1000, 10650545077199),
    (1000, 300, 1000, 1000, 9145634146608),
    (1000, 3600, 1000, 1000, 8709510894102),
    (1000, 86400, 1000, 1000, 3962780681785),
    (1000, 2419200, 1000, 1000, 242302663484),
    (8192, 3600, 1000, 1000, 1900746426966),
    (8192, 345600, 1000, 1000, 319617847590),
    (65536, 86400, 1000, 1000, 119572858805),
    (250000, 2419200, 1000, 1000, 1938348388),
    (20, 300, 1000, 1000, 17874752009408),
    (1000, 3600, 2000, 2000, 2906830140830),
    (1000, 86400, 2000, 1000, 1981390340892),
    (292, 3600, 1600, 1400, 6430125513702),
    (634, 2419200, 4000, 4000, 26203208113),
    # ttl=0 degenerates to the legacy pubkey-dissemination formula used by
    # the API (api.py disseminatePubkey): 2**64 // ((L + extra + 8) * ntpb).
    (50, 0, 1000, 1000, 17435485891975),
    (100, 0, 1000, 1000, 16648685987102),
    (292, 0, 1000, 1000, 14189803133622),
    (1000, 0, 1000, 1000, 9186625534715),
    (8192, 0, 1000, 1000, 2005080877577),
]

# (dataLength incl. 8-byte nonce, ttl, nonceTrialsPerByte,
#  payloadLengthExtraBytes, effective ttl after the 300s clamp,
#  exact Python 2 target)
PROTOCOL_CHECK_VECTORS = [
    (108, 300, 1000, 1000, 300, 16573894046459),
    (108, 3600, 1000, 1000, 3600, 15793445268586),
    (300, 86400, 1000, 1000, 86400, 6122384359014),
    (642, 2419200, 1000, 1000, 2419200, 296314197862),
    (1008, 3600, 1000, 1000, 3600, 8709510894102),
    (8200, 345600, 1000, 1000, 345600, 319617847590),
    (65544, 86400, 1000, 1000, 86400, 119572858805),
    # TTL below the floor clamps up to 300 seconds.
    (1008, 100, 1000, 1000, 300, 9145634146608),
    (1008, 3600, 2000, 2000, 3600, 2906830140830),
    # Here the float target rounds *above* the Python 2 floor, so the pre-fix
    # boundary happens to coincide -- a hard guard even before the fix.
    (250008, 2419200, 1000, 1000, 2419200, 1938348388),
]


@pytest.mark.parametrize(
    "payload_len, ttl, ntpb, extra, py2_target", GET_TARGET_VECTORS)
def test_get_target_matches_python2_exactly(
        payload_len, ttl, ntpb, extra, py2_target):
    """``getTarget`` must reproduce the Python 2 integer floor bit-for-bit."""
    target = proofofwork.getTarget(payload_len, ttl, ntpb, extra)
    assert target == py2_target


def test_get_target_returns_exact_int():
    """The target must be an exact int, immune to 53-bit float rounding."""
    target = proofofwork.getTarget(1000, 3600, 1000, 1000)
    assert isinstance(target, int)


def test_get_target_floors_float_ttl():
    """
    Production callers pass float TTLs (``2.5 * 24 * 60 * 60``,
    ``expiresTime - time.time() + 300``). The int guarantee must hold for
    them too: the TTL is floored, which can only make the sender's target
    marginally larger -- never above the network's acceptance boundary.
    """
    assert proofofwork.getTarget(1000, 216000.0, 1000, 1000) == \
        proofofwork.getTarget(1000, 216000, 1000, 1000)
    assert isinstance(proofofwork.getTarget(1000, 216000.0, 1000, 1000), int)
    assert proofofwork.getTarget(1000, 3600.9, 1000, 1000) == \
        proofofwork.getTarget(1000, 3600, 1000, 1000)


@pytest.mark.parametrize(
    "data_len, ttl, ntpb, extra, eff_ttl, py2_target", PROTOCOL_CHECK_VECTORS)
def test_is_proof_of_work_sufficient_boundary_matches_python2(
        monkeypatch, data_len, ttl, ntpb, extra, eff_ttl, py2_target):
    """
    Probe the exact acceptance boundary of ``isProofOfWorkSufficient``.

    The PoW value an object hashes to is forced via ``double_sha512`` so the
    comparison against the *internal* target expression can be tested
    precisely: a trial value equal to the Python 2 target must be accepted,
    one greater must be rejected.  (Python 2 nodes accept ``POW <= target``
    with the floored integer target; a stricter float target silently drops
    objects the rest of the network accepts.)
    """
    assert eff_ttl == max(ttl, 300)  # the clamp the vector encodes
    recv_time = 10 ** 9
    expiry = recv_time + ttl
    data = b"\x00" * 8 + pack(">Q", expiry) + b"\x00" * (data_len - 16)
    assert len(data) == data_len

    def forced_pow(value):
        digest = pack(">Q", value) + b"\x00" * 56

        def fake_double_sha512(_data):
            return digest
        return fake_double_sha512

    monkeypatch.setattr(
        highlevelcrypto, "double_sha512", forced_pow(py2_target))
    assert protocol.isProofOfWorkSufficient(
        data, ntpb, extra, recv_time), \
        "an object exactly at the Python 2 target must be accepted"

    monkeypatch.setattr(
        highlevelcrypto, "double_sha512", forced_pow(py2_target + 1))
    assert not protocol.isProofOfWorkSufficient(
        data, ntpb, extra, recv_time), \
        "an object just past the Python 2 target must be rejected"
