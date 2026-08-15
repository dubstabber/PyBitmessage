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


#: Every EC symbol the ctypes wrapper binds, frozen so that a removal names
#: itself. Enumerated from the loaded binding rather than copied from a doc
#: page, after a first attempt listing only the ones I believed deprecated
#: turned out to miss twelve.
#:
#: **19 of these are deprecated in OpenSSL 3.0** and are on the LIVE daemon
#: path -- address generation, ECDSA sign and verify, ECIES encrypt and
#: decrypt all go through them. PLAN.md keeps the EVP_PKEY/OSSL_PARAM
#: migration deferred and the adversarial review agreed: every shipping
#: libcrypto still exports symbols deprecated back in 0.9.8, no mainstream
#: distro builds --no-deprecated, and OpenSSL 4.0 has no announced date.
#:
#: The three ``*_affine_coordinates`` / ``set_compressed_coordinates`` names
#: without the ``GFp`` suffix are the OpenSSL 3 *replacements*; openssl.py
#: already tries those first and falls back, which is the pattern the rest of
#: the file will need when the migration finally comes due.
BOUND_EC_SYMBOLS = (
    "ECDH_compute_key",
    "ECDSA_sign",
    "ECDSA_verify",
    "EC_GROUP_get0_generator",
    "EC_GROUP_get_cofactor",
    "EC_GROUP_get_order",
    "EC_GROUP_new_by_curve_name",
    "EC_KEY_OpenSSL",
    "EC_KEY_check_key",
    "EC_KEY_free",
    "EC_KEY_generate_key",
    "EC_KEY_get0_group",
    "EC_KEY_get0_private_key",
    "EC_KEY_get0_public_key",
    "EC_KEY_new_by_curve_name",
    "EC_KEY_set_group",
    "EC_KEY_set_method",
    "EC_KEY_set_private_key",
    "EC_KEY_set_public_key",
    "EC_POINT_add",
    "EC_POINT_cmp",
    "EC_POINT_copy",
    "EC_POINT_free",
    "EC_POINT_get_affine_coordinates",
    "EC_POINT_get_affine_coordinates_GFp",
    "EC_POINT_mul",
    "EC_POINT_new",
    "EC_POINT_set_affine_coordinates",
    "EC_POINT_set_affine_coordinates_GFp",
    "EC_POINT_set_compressed_coordinates",
    "EC_POINT_set_to_infinity",
)


@pytest.mark.parametrize("symbol", BOUND_EC_SYMBOLS)
def test_ec_symbol_still_resolves(symbol):
    """
    Parametrised so a failure names the exact symbol that disappeared.

    Without this the first sign of trouble is loadOpenSSL raising, and until
    Phase 6.12 that message said "Couldn't find and load the OpenSSL
    library. You must install it." -- on a machine where OpenSSL is
    installed and working.
    """
    assert hasattr(OpenSSL, symbol), (
        "OpenSSL no longer provides %s. If it is one of the 19 deprecated in "
        "3.0, this is the EVP_PKEY/OSSL_PARAM migration deferred in "
        "docs/modernization/PLAN.md coming due; phase-6-plan.md item 6.13 "
        "has the staged plan." % symbol)


def test_the_ec_symbol_census_is_complete():
    """
    Guard the list above against drift. A new binding that nobody adds here
    is silently uncovered -- the same hand-maintained-omission failure that
    let the curses UI rot (see test_python3_port_status.py), and the reason
    that file now derives its list instead of trusting one.
    """
    bound = {
        name for name in dir(OpenSSL)
        if name.startswith(('EC_KEY_', 'EC_POINT_', 'EC_GROUP_', 'ECDH_',
                            'ECDSA_'))}
    assert bound == set(BOUND_EC_SYMBOLS), (
        'EC bindings changed; update BOUND_EC_SYMBOLS.\n'
        'newly bound: %s\nno longer bound: %s'
        % (sorted(bound - set(BOUND_EC_SYMBOLS)),
           sorted(set(BOUND_EC_SYMBOLS) - bound)))


def test_a_missing_symbol_is_named_rather_than_blamed_on_the_user(monkeypatch):
    """
    Phase 6.12. Every candidate library's exception was discarded, and the
    loop then raised "Couldn't find and load the OpenSSL library. You must
    install it." -- so a libcrypto that is present but does not export a
    symbol this module binds (an --no-deprecated build, or a future major
    release that drops the low-level EC API) told the user to install
    software they already have.

    Driven by calling loadOpenSSL() again with the binding constructor
    stubbed. Stubbing ctypes.CDLL globally does not work: ctypes.util's
    find_library calls CDLL(None) itself, so the stub escapes the function
    under test entirely -- the first version of this test failed for that
    reason rather than for the reason it was written.
    """
    import pyelliptic.openssl as module

    def missing_symbol(library):
        raise AttributeError('EC_KEY_new_by_curve_name')

    monkeypatch.setattr(module, '_OpenSSL', missing_symbol)

    with pytest.raises(Exception) as exc:
        module.loadOpenSSL()

    message = str(exc.value)
    assert 'EC_KEY_new_by_curve_name' in message, message
    assert 'You must install it' not in message, (
        'still telling the user to install OpenSSL when it is installed')
    assert 'OPENSSL_NO_DEPRECATED' in message
    # and the real binding must be untouched by the failed reload
    assert hasattr(module.OpenSSL, 'EC_KEY_new_by_curve_name')


def test_no_library_at_all_still_says_what_was_tried(monkeypatch):
    """
    The other branch must stay useful: when nothing loads, name the
    candidates rather than leaving the operator to guess what was searched.
    """
    import pyelliptic.openssl as module

    def nothing_here(library):
        raise OSError('%s: cannot open shared object file' % library)

    monkeypatch.setattr(module, '_OpenSSL', nothing_here)

    with pytest.raises(Exception) as exc:
        module.loadOpenSSL()

    message = str(exc.value)
    assert 'libcrypto' in message, message
    assert 'Tried' in message, message
    assert 'You must install it' in message, (
        'this branch is the one where that advice is actually correct')


def test_a_none_candidate_is_skipped_not_loaded(monkeypatch):
    """
    find_library() returns None when it finds nothing, and its result is
    appended to the candidate list unconditionally. Passing None to the
    loader would produce "cannot open shared object file: None" as the
    reported cause, which names nothing useful.
    """
    import pyelliptic.openssl as module
    tried = []

    def record(library):
        tried.append(library)
        raise OSError('nope')

    monkeypatch.setattr(module, '_OpenSSL', record)
    with pytest.raises(Exception):
        module.loadOpenSSL()

    assert tried, 'no candidate was tried at all'
    assert None not in tried
