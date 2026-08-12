"""
Regression tests for :mod:`helper_bitcoin` -- the vanity Bitcoin/testnet
address derivation shown (under debug logging) when a v1 address pubkey is
processed.  This was network-triggerable dead-on-arrival code under Python 3:
``'\\x00' + ripe.digest()`` was a str+bytes ``TypeError`` and
``bytes[0] == '\\x00'`` compared int to str.

The mainnet vector is the classic secp256k1 example from the Bitcoin wiki
(https://en.bitcoin.it/wiki/Technical_background_of_version_1_Bitcoin_addresses),
i.e. an *external* source of truth for the whole
sha256 -> ripemd160 -> base58check pipeline.
"""
from binascii import unhexlify

import pytest

import helper_bitcoin

pytestmark = pytest.mark.crypto

# Bitcoin wiki worked example: this uncompressed pubkey hashes to address
# 16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM.
WIKI_PUBKEY = unhexlify(
    "0450863ad64a87ae8a2fe83c1af1a8403cb53f53e486d8511dad8a04887e5b2352"
    "2cd470243453a299fa9e77237716103abc11a1df38855ed6f2ee187e9c582ba6")
WIKI_ADDRESS = "16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM"

BASE58_ALPHABET = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _base58check_decode(address):
    """Independent base58check decode: returns (version byte, payload)."""
    import hashlib

    num = 0
    for char in address.encode():
        num = num * 58 + BASE58_ALPHABET.index(bytes([char]))
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big")
    # Each leading '1' encodes a zero byte.
    pad = len(address) - len(address.lstrip("1"))
    raw = b"\x00" * pad + raw
    payload, checksum = raw[:-4], raw[-4:]
    assert hashlib.sha256(
        hashlib.sha256(payload).digest()).digest()[:4] == checksum
    return payload[0:1], payload[1:]


def test_mainnet_address_matches_bitcoin_wiki_vector():
    assert helper_bitcoin.calculateBitcoinAddressFromPubkey(
        WIKI_PUBKEY) == WIKI_ADDRESS


def test_testnet_address_structure():
    """Same hash160, version byte 0x6f, valid checksum."""
    mainnet_ver, mainnet_h160 = _base58check_decode(
        helper_bitcoin.calculateBitcoinAddressFromPubkey(WIKI_PUBKEY))
    testnet_ver, testnet_h160 = _base58check_decode(
        helper_bitcoin.calculateTestnetAddressFromPubkey(WIKI_PUBKEY))
    assert mainnet_ver == b"\x00"
    assert testnet_ver == b"\x6f"
    assert mainnet_h160 == testnet_h160
    assert len(mainnet_h160) == 20


def test_wrong_length_pubkey_returns_error_string():
    """The historical contract: log an error and return "error", not raise."""
    assert helper_bitcoin.calculateBitcoinAddressFromPubkey(b"\x04" * 64) \
        == "error"
    assert helper_bitcoin.calculateTestnetAddressFromPubkey(b"") == "error"
