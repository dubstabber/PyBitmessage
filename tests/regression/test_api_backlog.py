"""
Phase 4.8 API-sweep backlog — the last defects the live-daemon sweep left open.

The sweep drove all 51 API methods against running daemons. Most defects it
found were fixed in earlier 4.8 commits; these are the tail:

* ``disseminatePreEncryptedMsg`` did no length or expiry sanity check. A short
  string was unpacked into a garbage stream number and announced to peers (or,
  shorter still, raised ``struct.error`` reported as an opaque *Unexpected API
  Failure*); a long-expired object hit a trivially easy PoW target, was
  reported with a fresh inventory hash, and was then dropped by every peer. It
  now guards length, a parseable object, a stream number, and expiry. The same
  expiry guard was added to ``disseminatePubkey`` -- it previously clamped the
  TTL to 300 and announced the dead object anyway -- so the two siblings match.
* ``deleteSubscription`` accepted a malformed address and answered *Deleted
  subscription if it existed.*, unlike every sibling that calls
  ``_verifyAddress``.
* Non-UTF-8 subjects and bodies were accepted on send and came back as the
  recipient's *message is corrupt* placeholder (helper_msgcoding decodes with
  ``errors='replace'``). ``addSubscription`` rejects a non-UTF-8 label with
  error 17; send now applies the same contract.
* Cross-variant cosmetics: ``add()`` returned a JSON string under the legacy
  variant but a number under xml (the legacy wrapper only passed int/str
  through); inbox ``receivedTime`` was a JSON string (TEXT column affinity)
  while sent ``lastActionTime`` was a number (INTEGER affinity).
"""

import base64
from struct import pack

import pytest

import api as api_module
from api import APIError
from bmconfigparser import config


def _dispatcher(method):
    """A bare dispatcher with ``_method`` set, as ``_handle_request`` does."""
    dispatcher = api_module.BMRPCDispatcher()
    dispatcher._method = method  # noqa: SLF001
    return dispatcher


# --------------------------------------------------------------------------- #
# disseminatePreEncryptedMsg: length and expiry sanity                         #
# --------------------------------------------------------------------------- #
def _prepared_object(
        expires, object_type=2, version=b'\x01', stream=b'\x01', nonce=0):
    """A nonce-prefixed protocol-v3 object, as the API command expects.

    After the 4-byte object type come two varints -- the object version
    and the stream number -- which is what ``decodeObjectParameters``
    reads (and what ``_pubkey_object`` in test_api_hardening mirrors).
    """
    return (pack('>Q', nonce) + pack('>Q', expires) + pack('>I', object_type)
            + version + stream + b'\x00\x00\x00\x00')


def test_disseminate_prepared_rejects_a_short_object():
    """Below the header floor there is nothing to parse, only garbage."""
    dispatcher = _dispatcher('disseminatePreEncryptedMsg')
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDisseminatePreparedObject(
            api_module.to_hex(b'\x00' * 10))
    assert caught.value.faultCode == 28
    assert 'too short' in caught.value.faultString


def test_disseminate_prepared_rejects_an_expired_object():
    """A long-expired object PoWs instantly, is announced, then dropped."""
    dispatcher = _dispatcher('disseminatePreEncryptedMsg')
    payload = _prepared_object(expires=1)  # 1970, unambiguously expired
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDisseminatePreparedObject(api_module.to_hex(payload))
    assert caught.value.faultCode == 28
    assert 'expired' in caught.value.faultString


def test_disseminate_prepared_rejects_a_missing_stream():
    """A zero stream varint means the object is announced to nobody."""
    import time
    dispatcher = _dispatcher('disseminatePreEncryptedMsg')
    payload = _prepared_object(
        expires=int(time.time()) + 3600, stream=b'\x00')
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDisseminatePreparedObject(api_module.to_hex(payload))
    assert caught.value.faultCode == 28
    assert 'stream number' in caught.value.faultString


def test_disseminate_prepared_rejects_unparseable_bytes():
    """A malformed varint reaches, and is caught by, the parse guard.

    Long enough to pass the length floor, but the object-version varint
    is a 0xfd lead byte (which claims two more bytes) with nothing after
    it, so decodeVarint raises varintDecodeError. That exception is in
    the guard's except tuple, so the caller gets the method's own
    'cannot parse' error rather than the generic malformed-varint (26)
    from the dispatcher -- and, crucially, the guard branch is exercised.
    """
    import time
    dispatcher = _dispatcher('disseminatePreEncryptedMsg')
    payload = (pack('>Q', 0) + pack('>Q', int(time.time()) + 3600)
               + pack('>I', 2) + b'\xfd')  # truncated 0xfd varint
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDisseminatePreparedObject(api_module.to_hex(payload))
    assert caught.value.faultCode == 28
    assert 'cannot parse' in caught.value.faultString


def test_disseminate_prepared_accepts_a_valid_future_object(monkeypatch):
    """The guards must not reject a well-formed, unexpired object.

    A guard that over-rejects would pass every rejection test above while
    quietly breaking the command. Drive a valid object (with a non-zero
    nonce, so no real PoW runs) through to the inventory announce, with
    the inventory/queue tail stubbed out.
    """
    import time
    dispatcher = _dispatcher('disseminatePreEncryptedMsg')
    sentinel = b'\xab' * 32
    monkeypatch.setattr(api_module, 'calculateInventoryHash', lambda p: sentinel)
    monkeypatch.setattr(api_module.state, 'Inventory', {})
    announced = []
    monkeypatch.setattr(
        api_module.invQueue, 'put', lambda item: announced.append(item))

    payload = _prepared_object(expires=int(time.time()) + 3600, nonce=12345)
    result = dispatcher.HandleDisseminatePreparedObject(
        api_module.to_hex(payload))

    assert result == api_module.to_hex(sentinel)
    assert sentinel in api_module.state.Inventory
    assert announced == [(1, sentinel)]        # (stream, inventoryHash)


def test_disseminate_pubkey_rejects_an_expired_object():
    """Parity: disseminatePubkey used to PoW and announce a dead pubkey.

    It read the expiry, clamped a negative TTL up to 300, did the PoW,
    and inserted/announced the object anyway. It now rejects an expired
    object up front like the pre-encrypted path -- which also keeps this
    test from triggering a real proof of work.
    """
    dispatcher = _dispatcher('disseminatePubkey')
    # expiry in 1970 (offset 0, no nonce prefix on this command), padded
    # past the 12-byte floor with a 4-byte object type.
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDissimatePubKey(
            api_module.to_hex(pack('>Q', 1) + pack('>I', 1)))
    assert caught.value.faultCode == 28
    assert 'expired' in caught.value.faultString


# --------------------------------------------------------------------------- #
# deleteSubscription: address validation, like every sibling                   #
# --------------------------------------------------------------------------- #
def test_delete_subscription_rejects_a_malformed_address():
    """It used to report success for outright garbage."""
    dispatcher = _dispatcher('deleteSubscription')
    with pytest.raises(APIError) as caught:
        dispatcher.HandleDeleteSubscription('not-a-bitmessage-address')
    # any of _verifyAddress's decode failures, never 'Deleted ... if it
    # existed.'
    assert caught.value.faultCode in (7, 8, 9, 10, 26)


def test_delete_subscription_rejects_a_bad_checksum():
    """A structurally valid address with a broken checksum is error 8."""
    dispatcher = _dispatcher('deleteSubscription')
    with pytest.raises(APIError) as caught:
        # a real address with its last character flipped
        dispatcher.HandleDeleteSubscription(
            'BM-2cWy7cvHoq3f1rYMerRJp8PT653jjSuEdX')
    assert caught.value.faultCode == 8


# --------------------------------------------------------------------------- #
# Non-UTF-8 subjects and bodies are rejected on send                           #
# --------------------------------------------------------------------------- #
def test_require_utf8_accepts_valid_text():
    api_module.BMRPCDispatcher._require_utf8(b'plain', 'Subject')
    api_module.BMRPCDispatcher._require_utf8(
        'ümläut'.encode('utf-8'), 'Message')


def test_require_utf8_rejects_invalid_bytes():
    with pytest.raises(APIError) as caught:
        api_module.BMRPCDispatcher._require_utf8(b'\xff\xfe', 'Subject')
    assert caught.value.faultCode == 17
    assert 'Subject' in caught.value.faultString


def test_send_message_rejects_a_non_utf8_body():
    """The UTF-8 check runs before any address/keys.dat lookup."""
    dispatcher = _dispatcher('sendMessage')
    with pytest.raises(APIError) as caught:
        dispatcher.HandleSendMessage(
            'BM-to', 'BM-from',
            base64.b64encode(b'subject').decode('ascii'),
            base64.b64encode(b'\xff\xfe body').decode('ascii'))
    assert caught.value.faultCode == 17
    assert 'Message' in caught.value.faultString


def test_send_broadcast_rejects_a_non_utf8_subject():
    dispatcher = _dispatcher('sendBroadcast')
    with pytest.raises(APIError) as caught:
        dispatcher.HandleSendBroadcast(
            'BM-from',
            base64.b64encode(b'\xff\xfe subject').decode('ascii'),
            base64.b64encode(b'body').decode('ascii'))
    assert caught.value.faultCode == 17
    assert 'Subject' in caught.value.faultString


# --------------------------------------------------------------------------- #
# Cross-variant cosmetics                                                      #
# --------------------------------------------------------------------------- #
def test_legacy_wrapper_passes_float_through():
    """add() returned "4.0" (a JSON string) under legacy, 4.0 under xml.

    The legacy wrapper json.dumps()'d anything that was not int or str, so
    a float result was stringified. It now passes floats through too, so
    the two variants agree.
    """
    config.setTemp('bitmessagesettings', 'apivariant', 'legacy')
    try:
        def handler(self, a, b):
            """a stand-in for the numeric add() command"""
            return a + b

        wrapped = api_module.command('adder')(handler)
        result = wrapped(None, 2.5, 1.5)
        assert result == 4.0
        assert isinstance(result, float)        # not the string "4.0"
        assert wrapped(None, 2, 3) == 5         # int still passes through
    finally:
        config._temp.get('bitmessagesettings', {}).pop('apivariant', None)


def test_inbox_received_time_is_numeric():
    """inbox.received (TEXT affinity) came back as the str '1600000000'.

    sent.lastactiontime (INTEGER affinity) came back as a number, so the
    two timestamp fields had different JSON types. Coerce the inbox one.
    """
    dumped = api_module.BMRPCDispatcher._dump_inbox_message(
        b'msgid', 'BM-to', 'BM-from', b'subj', '1600000000', b'body', 2, False)
    assert dumped['receivedTime'] == 1600000000
    assert isinstance(dumped['receivedTime'], int)


def test_inbox_received_time_survives_an_int_column():
    dumped = api_module.BMRPCDispatcher._dump_inbox_message(
        b'msgid', 'BM-to', 'BM-from', b'subj', 1600000000, b'body', 2, False)
    assert dumped['receivedTime'] == 1600000000


def test_inbox_received_time_leaves_corrupt_values_alone():
    """A non-numeric value must not turn the whole listing into an error."""
    dumped = api_module.BMRPCDispatcher._dump_inbox_message(
        b'msgid', 'BM-to', 'BM-from', b'subj', 'not-a-number', b'body', 2,
        False)
    assert dumped['receivedTime'] == 'not-a-number'
