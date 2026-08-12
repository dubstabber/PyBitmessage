"""
Calculates bitcoin and testnet address from pubkey
"""

import hashlib

from debug import logger
from pyelliptic import arithmetic


def _address_from_pubkey(pubkey, prefix):
    """base58check-encode *pubkey* hashed under the given version *prefix*"""
    if len(pubkey) != 65:
        logger.error('Could not calculate Bitcoin address from pubkey because'
                     ' function was passed a pubkey that was'
                     ' %i bytes long rather than 65.', len(pubkey))
        return "error"
    ripe = hashlib.new('ripemd160')
    sha = hashlib.new('sha256')
    sha.update(pubkey)
    ripe.update(sha.digest())
    ripeWithPrefix = prefix + ripe.digest()

    checksum = hashlib.sha256(hashlib.sha256(
        ripeWithPrefix).digest()).digest()[:4]
    binaryBitcoinAddress = ripeWithPrefix + checksum
    numberOfZeroBytesOnBinaryBitcoinAddress = 0
    while binaryBitcoinAddress[0:1] == b'\x00':
        numberOfZeroBytesOnBinaryBitcoinAddress += 1
        binaryBitcoinAddress = binaryBitcoinAddress[1:]
    base58encoded = arithmetic.changebase(
        binaryBitcoinAddress, 256, 58).decode('ascii')
    return "1" * numberOfZeroBytesOnBinaryBitcoinAddress + base58encoded


def calculateBitcoinAddressFromPubkey(pubkey):
    """Calculate bitcoin address from given pubkey (65 bytes long binary)"""
    return _address_from_pubkey(pubkey, b'\x00')


def calculateTestnetAddressFromPubkey(pubkey):
    """Calculate testnet address (version byte 0x6f) from given pubkey"""
    return _address_from_pubkey(pubkey, b'\x6f')
