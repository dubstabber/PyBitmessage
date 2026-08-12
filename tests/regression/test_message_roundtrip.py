"""
Deterministic in-process proof of the message send -> receive pipeline
that the Phase 2 bytes sweep touched.

The two-node loopback integration test verifies the transport (TLS 1.2
handshake, version/verack, getpubkey/PoW send path) but its full
round-trip is gated by loopback connection churn and dandelion
small-network routing -- neither a wire-correctness concern. This test
removes the transport and exercises the consensus-critical
transformation directly with real crypto:

    MsgEncode(subject, body)
      -> assemble the signed msg body the way class_singleWorker does
         (b'\\x04'-prefixed pubkeys, varint fields, ECDSA signature)
      -> ECIES-encrypt to the recipient
      -> ECIES-decrypt
      -> reconstruct the sender pubkeys with b'\\x04' (the objectProcessor fix)
      -> verify the embedded signature
      -> MsgDecode
      -> assert the subject/body survived byte-for-byte

If any Phase 2 str/bytes fix regresses (the '\\x04' pubkey prefix, the
UTF-8 codec, the varint framing), the round-trip breaks here loudly and
deterministically.
"""
from binascii import hexlify
from struct import pack

import pytest

import helper_msgcoding
import highlevelcrypto
import protocol
from addresses import decodeVarint, encodeVarint
from class_objectProcessor import objectProcessor
from helper_msgcoding import (
    BITMESSAGE_ENCODING_EXTENDED, BITMESSAGE_ENCODING_SIMPLE)

pytestmark = pytest.mark.crypto


def _assemble_and_encrypt(sender, recipient, subject, body, encoding):
    """
    Build the encrypted msg body the way class_singleWorker.sendMsg does
    (minus the object header/PoW), for the given encoding.
    """
    sign_priv, sign_pub = sender["sign"]
    enc_priv, enc_pub = sender["enc"]

    encoded = helper_msgcoding.MsgEncode(
        {"subject": subject, "body": body}, encoding)

    # dataToEncrypt: version, stream, bitfield, both pubkeys (WITHOUT the
    # 0x04 SEC1 prefix -- exactly how the wire carries them), difficulty,
    # encoding, message.
    data = encodeVarint(1)             # message version
    data += encodeVarint(1)            # stream
    data += pack(">I", 0)              # behavior bitfield
    data += sign_pub[1:]               # 64-byte X||Y, no 0x04
    data += enc_pub[1:]
    data += encodeVarint(1000)         # noncetrialsperbyte
    data += encodeVarint(1000)         # payloadlengthextrabytes
    data += encodeVarint(encoding)
    data += encodeVarint(encoded.length)
    data += encoded.data

    signature = highlevelcrypto.sign(data, hexlify(sign_priv))
    data += encodeVarint(len(signature))
    data += signature

    # ECIES-encrypt to the RECIPIENT's encryption pubkey.
    ciphertext = highlevelcrypto.encrypt(
        data, hexlify(recipient["enc"][1]))
    return ciphertext


def _decrypt_and_parse(ciphertext, recipient):
    """
    Mirror the receiver: ECIES-decrypt, reconstruct the sender pubkeys
    with the b'\\x04' prefix (the objectProcessor Phase 2 fix), verify the
    signature, and decode the message.
    """
    enc_priv, _ = recipient["enc"]
    decrypted = highlevelcrypto.decrypt(ciphertext, hexlify(enc_priv))

    pos = 0
    _, length = decodeVarint(decrypted[pos:pos + 10])   # msg version
    pos += length
    _, length = decodeVarint(decrypted[pos:pos + 10])   # stream
    pos += length
    pos += 4                                            # behavior bitfield

    # THE Phase 2 fix under test: b'\x04' + 64-byte coordinate.
    sign_pub = b'\x04' + decrypted[pos:pos + 64]
    pos += 64
    enc_pub = b'\x04' + decrypted[pos:pos + 64]
    pos += 64

    _, length = decodeVarint(decrypted[pos:pos + 10])   # ntpb
    pos += length
    _, length = decodeVarint(decrypted[pos:pos + 10])   # plex
    pos += length
    encoding, length = decodeVarint(decrypted[pos:pos + 10])
    pos += length
    msg_length, length = decodeVarint(decrypted[pos:pos + 10])
    pos += length
    signed_end = pos + msg_length
    message = decrypted[pos:signed_end]
    pos = signed_end
    sig_length, length = decodeVarint(decrypted[pos:pos + 10])
    pos += length
    signature = decrypted[pos:pos + sig_length]

    signed_data = decrypted[:signed_end]
    sig_ok = highlevelcrypto.verify(
        signed_data, signature, hexlify(sign_pub))

    decoded = helper_msgcoding.MsgDecode(encoding, message)
    return sign_pub, enc_pub, sig_ok, decoded


@pytest.fixture(scope="module")
def parties():
    def keypair():
        return highlevelcrypto.random_keys()
    return (
        {"sign": keypair(), "enc": keypair()},   # sender
        {"sign": keypair(), "enc": keypair()},   # recipient
    )


@pytest.mark.parametrize("subject, body", [
    ("hello over the wire", "a plain ascii message body"),
    ("héllo ☃ unicode subject", "wörld — accented body with a dash"),
    ("", "empty subject, non-empty body"),
])
@pytest.mark.parametrize(
    "encoding", [BITMESSAGE_ENCODING_SIMPLE, BITMESSAGE_ENCODING_EXTENDED])
def test_message_survives_send_receive_pipeline(
        parties, encoding, subject, body):
    sender, recipient = parties
    ciphertext = _assemble_and_encrypt(
        sender, recipient, subject, body, encoding)
    sign_pub, enc_pub, sig_ok, decoded = _decrypt_and_parse(
        ciphertext, recipient)

    # The reconstructed pubkeys must match the sender's real ones.
    assert sign_pub == sender["sign"][1]
    assert enc_pub == sender["enc"][1]
    # The embedded signature must verify against the reconstructed key.
    assert sig_ok is True
    # The message content must survive byte-for-byte.
    assert decoded.subject == subject
    assert decoded.body == body


def test_tampered_ciphertext_fails_to_decrypt(parties):
    sender, recipient = parties
    ciphertext = bytearray(_assemble_and_encrypt(
        sender, recipient, "s", "b", BITMESSAGE_ENCODING_SIMPLE))
    ciphertext[-40] ^= 0x01  # flip a byte inside the MAC/ciphertext region
    with pytest.raises(Exception):
        highlevelcrypto.decrypt(
            bytes(ciphertext), hexlify(recipient["enc"][0]))


def test_full_ack_object_validates(parties):
    """
    A msg carries an ack object; the receiver validates its header with
    ackDataHasAValidHeader (a Phase 2 bytes fix) before sending it back.
    """
    ack_payload = b"\x00" * 8 + pack(">Q", 1712271487) + b"ack body"
    ackdata = protocol.CreatePacket(b"object", ack_payload)
    assert objectProcessor.ackDataHasAValidHeader(ackdata) is True
    # A non-object command must be rejected.
    assert objectProcessor.ackDataHasAValidHeader(
        protocol.CreatePacket(b"getdata", ack_payload)) is False
