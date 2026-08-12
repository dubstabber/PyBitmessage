"""
Regression tests for :mod:`highlevelcrypto` -- the high-level crypto API that
Bitmessage uses for message signing, encryption, address keys and hashing.

Everything here runs on the **secp256k1** curve (the curve Bitmessage actually
uses) and is confirmed working on Python 3.14 + OpenSSL 3.5.x. These are the
single most important regression guards for the upgrade: if the ctypes/OpenSSL
binding in ``pyelliptic`` is disturbed during the port, these break loudly.

See also :mod:`tests.regression.test_pyelliptic_ecc`, which documents the one
crypto path that is *not* usable on a modern OpenSSL build (the ``sect283r1``
binary-field curve).
"""
import hashlib
from binascii import hexlify

import pytest

import highlevelcrypto

pytestmark = pytest.mark.crypto


# --------------------------------------------------------------------------- #
# Keys                                                                         #
# --------------------------------------------------------------------------- #
def test_random_keys_shapes(keypair):
    """A fresh keypair is a 32-byte secret and a 65-byte uncompressed point."""
    priv, pub = keypair
    assert isinstance(priv, bytes) and isinstance(pub, bytes)
    assert len(priv) == 32
    assert len(pub) == 65
    # 0x04 == uncompressed SEC1 point prefix
    assert pub[0] == 0x04


def test_pointmult_matches_random_keys(keypair):
    """``pointMult(secret)`` must reproduce the public point of that secret."""
    priv, pub = keypair
    assert highlevelcrypto.pointMult(priv) == pub


def test_pointmult_is_deterministic(keypair):
    priv, _ = keypair
    assert highlevelcrypto.pointMult(priv) == highlevelcrypto.pointMult(priv)


def test_deterministic_keys_are_reproducible():
    """Same passphrase+nonce -> same keypair (used for deterministic addresses)."""
    a = highlevelcrypto.deterministic_keys(b"correct horse", b"\x00")
    b = highlevelcrypto.deterministic_keys(b"correct horse", b"\x00")
    assert a == b
    # Different nonce -> different key.
    c = highlevelcrypto.deterministic_keys(b"correct horse", b"\x01")
    assert c != a


# --------------------------------------------------------------------------- #
# ECDSA signing / verification                                                #
# --------------------------------------------------------------------------- #
def test_sign_then_verify_roundtrip(keypair):
    priv, pub = keypair
    msg = b"The quick brown fox jumps over the lazy dog"
    sig = highlevelcrypto.sign(msg, hexlify(priv))
    assert highlevelcrypto.verify(msg, sig, hexlify(pub))


def test_verify_rejects_tampered_message(keypair):
    priv, pub = keypair
    sig = highlevelcrypto.sign(b"authentic", hexlify(priv))
    assert not highlevelcrypto.verify(b"tampered", sig, hexlify(pub))


def test_verify_rejects_wrong_key(keypair):
    priv, _ = keypair
    _, other_pub = highlevelcrypto.random_keys()
    sig = highlevelcrypto.sign(b"data", hexlify(priv))
    assert not highlevelcrypto.verify(b"data", sig, hexlify(other_pub))


@pytest.mark.parametrize("alg", ["sha256", "sha1"])
def test_sign_verify_supported_digest_algorithms(keypair, alg):
    """Bitmessage selects the digest by pubkey/sig-version; both must round-trip."""
    priv, pub = keypair
    sig = highlevelcrypto.sign(b"payload", hexlify(priv), digestAlg=alg)
    assert highlevelcrypto.verify(b"payload", sig, hexlify(pub), digestAlg=alg)


# --------------------------------------------------------------------------- #
# ECIES-style encryption (message payload encryption)                         #
# --------------------------------------------------------------------------- #
def test_encrypt_decrypt_roundtrip(keypair):
    priv, pub = keypair
    plaintext = b"hello bitmessage" * 4
    ciphertext = highlevelcrypto.encrypt(plaintext, hexlify(pub))
    assert ciphertext != plaintext
    assert highlevelcrypto.decrypt(ciphertext, hexlify(priv)) == plaintext


def test_encrypt_is_nondeterministic(keypair):
    """A fresh ephemeral key + IV per call means two encryptions differ."""
    _, pub = keypair
    c1 = highlevelcrypto.encrypt(b"same plaintext", hexlify(pub))
    c2 = highlevelcrypto.encrypt(b"same plaintext", hexlify(pub))
    assert c1 != c2


def test_decrypt_with_wrong_key_fails(keypair):
    _, pub = keypair
    other_priv, _ = highlevelcrypto.random_keys()
    ciphertext = highlevelcrypto.encrypt(b"secret", hexlify(pub))
    # ECIES verifies the HMAC before returning plaintext, so a wrong key must
    # raise rather than silently return garbage.
    with pytest.raises(Exception):
        highlevelcrypto.decrypt(ciphertext, hexlify(other_priv))


# --------------------------------------------------------------------------- #
# Hashing                                                                      #
# --------------------------------------------------------------------------- #
def test_double_sha512_matches_reference():
    data = b"abc"
    expected = hashlib.sha512(hashlib.sha512(data).digest()).digest()
    assert highlevelcrypto.double_sha512(data) == expected


def test_inventory_hash_is_first_32_bytes_of_double_sha512():
    data = b"an arbitrary network object"
    inv = highlevelcrypto.calculateInventoryHash(data)
    assert len(inv) == 32
    assert inv == highlevelcrypto.double_sha512(data)[:32]


def test_to_ripe_is_20_bytes(keypair):
    """The address ripe is RIPEMD160(SHA512(sigkey + enckey)) -> 20 bytes."""
    _, pub = keypair
    _, pub2 = highlevelcrypto.random_keys()
    ripe = highlevelcrypto.to_ripe(pub, pub2)
    assert len(ripe) == 20


# --------------------------------------------------------------------------- #
# Secret RNG                                                                   #
# --------------------------------------------------------------------------- #
def test_random_bytes_uses_csprng():
    """``randomBytes`` must return the requested length and not be constant."""
    a = highlevelcrypto.randomBytes(32)
    b = highlevelcrypto.randomBytes(32)
    assert len(a) == len(b) == 32
    assert a != b  # astronomically unlikely to collide if CSPRNG-backed


# --------------------------------------------------------------------------- #
# Wallet Import Format (WIF)                                                   #
# --------------------------------------------------------------------------- #
def test_wif_roundtrip(keypair):
    priv, _ = keypair
    wif = highlevelcrypto.encodeWalletImportFormat(priv)
    decoded = highlevelcrypto.decodeWalletImportFormat(wif)
    assert decoded == priv


def test_wif_is_base58_mainnet_secret():
    """WIF for a secp256k1 secret starts with '5' (0x80 version byte)."""
    priv, _ = highlevelcrypto.random_keys()
    wif = highlevelcrypto.encodeWalletImportFormat(priv)
    first = chr(wif[0]) if isinstance(wif, (bytes, bytearray)) else wif[0]
    assert first == "5"
