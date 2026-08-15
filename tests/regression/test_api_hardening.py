"""
Phase 4.1 API hardening, and the Python 3 encoding breakage it exposed.

Everything here was found by driving the API of a *running* daemon (the
two-node Tor soak): on Python 3 ``hexlify``/``b64encode`` return ``bytes``,
and the legacy (default) apivariant serializes results with ``json.dumps``,
which cannot encode ``bytes`` at all. So ``sendMessage`` answered

    API Error 0021: Unexpected API Failure - Object of type bytes is not
    JSON serializable

*after* successfully queueing the message, and ``decodeAddress``,
``getAllSentMessages``, ``getAllInboxMessages``, the address/subscription
listings and ``getInventorySizeFromWallet`` failed the same way. Under the
XML-RPC variant it is worse than an error: ``bytes`` marshals as
``<base64>``, silently changing the client contract.

``shared.fixPotentiallyInvalidUTF8Data`` had a second, independent break:
it called ``.decode('utf-8')`` unconditionally, which raises
``AttributeError`` for the ``str`` values sqlite returns for TEXT columns.

Also pinned here: constant-time credential comparison, the defusedxml
network gate, and the daemon umask (private files were created 644/666).
"""

import base64
import http.client
import json
import os
import socketserver
import stat
import subprocess
import sys
import threading

import pytest

import api as api_module
import shared
from bmconfigparser import config

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# --------------------------------------------------------------------------- #
# Encoding helpers                                                             #
# --------------------------------------------------------------------------- #
def test_to_hex_returns_str_for_bytes():
    assert api_module.to_hex(b'\x00\xff') == '00ff'
    assert isinstance(api_module.to_hex(b'\x00\xff'), str)


def test_to_hex_accepts_str():
    """sqlite hands back str for TEXT columns even in blob-declared ones"""
    assert isinstance(api_module.to_hex('abc'), str)
    assert api_module.to_hex('abc') == '616263'


def test_to_b64_returns_str():
    assert api_module.to_b64(b'hello') == 'aGVsbG8='
    assert isinstance(api_module.to_b64(b'hello'), str)
    assert base64.b64decode(api_module.to_b64('hi')) == b'hi'


def test_to_b64_handles_non_ascii():
    assert base64.b64decode(
        api_module.to_b64('ümläut')).decode('utf-8') == 'ümläut'


# --------------------------------------------------------------------------- #
# The dicts the API returns must survive json.dumps (legacy apivariant)        #
# --------------------------------------------------------------------------- #
def test_dump_inbox_message_is_json_serializable():
    dumped = api_module.BMRPCDispatcher._dump_inbox_message(
        b'\x01\x02msgid', 'BM-to', 'BM-from', b'subject', '1600000000',
        b'body', 2, False)
    encoded = json.dumps(dumped)          # used to raise TypeError
    parsed = json.loads(encoded)
    assert parsed['msgid'] == '0102' + b'msgid'.hex()
    assert base64.b64decode(parsed['subject']) == b'subject'
    assert base64.b64decode(parsed['message']) == b'body'


def test_dump_inbox_message_accepts_str_columns():
    """TEXT columns come back as str; this used to raise AttributeError"""
    dumped = api_module.BMRPCDispatcher._dump_inbox_message(
        'msgid', 'BM-to', 'BM-from', 'subject', '1600000000',
        'body', 2, False)
    parsed = json.loads(json.dumps(dumped))
    assert base64.b64decode(parsed['subject']) == b'subject'


def test_dump_sent_message_is_json_serializable():
    dumped = api_module.BMRPCDispatcher._dump_sent_message(
        b'msgid', 'BM-to', 'BM-from', b'subject', '1600000000', b'body',
        2, 'sent', b'\xaa\xbbackdata')
    parsed = json.loads(json.dumps(dumped))
    assert parsed['ackData'].startswith('aabb')
    assert isinstance(parsed['msgid'], str)


# --------------------------------------------------------------------------- #
# shared.fixPotentiallyInvalidUTF8Data                                         #
# --------------------------------------------------------------------------- #
def test_fix_utf8_passes_str_through():
    assert shared.fixPotentiallyInvalidUTF8Data('plain text') == 'plain text'


def test_fix_utf8_decodes_bytes():
    assert shared.fixPotentiallyInvalidUTF8Data('ümläut'.encode()) == 'ümläut'


def test_fix_utf8_replaces_invalid_bytes():
    result = shared.fixPotentiallyInvalidUTF8Data(b'\xff\xfe not utf8')
    assert 'corrupt' in result
    assert isinstance(result, str)


# --------------------------------------------------------------------------- #
# Credential checking                                                          #
# --------------------------------------------------------------------------- #
class _AuthServer(socketserver.TCPServer):
    allow_reuse_address = True
    logRequests = False
    content_type = 'text/xml'

    def __init__(self):
        socketserver.TCPServer.__init__(
            self, ('127.0.0.1', 0), api_module.BMXMLRPCRequestHandler)

    def _marshaled_dispatch(self, data, dispatch_method=None):
        return b'<methodResponse/>'


def _request(authorization=None):
    server = _AuthServer()
    port = server.server_address[1]
    thread = threading.Thread(target=server.handle_request)
    thread.daemon = True
    thread.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        headers = {'Authorization': authorization} if authorization else {}
        conn.request('POST', '/', body=b'<request/>', headers=headers)
        status = conn.getresponse().status
        conn.close()
    finally:
        thread.join(timeout=10)
        server.server_close()
    return status


@pytest.fixture
def api_credentials(monkeypatch):
    # Phase 6.9 removed the 2 s sleep that used to be the brute-force brake
    # -- it ran on the single serve thread, so it charged every other caller
    # too. The brake is now a per-source failure counter; see
    # test_rejection_is_still_throttled below and
    # tests/regression/test_api_stalled_client.py.
    slept = []
    monkeypatch.setattr(api_module.time, 'sleep', slept.append)
    config.setTemp('bitmessagesettings', 'apiusername', 'apiuser')
    config.setTemp('bitmessagesettings', 'apipassword', 'p4ss:w0rd')
    yield slept
    config._temp.get('bitmessagesettings', {}).pop('apiusername', None)
    config._temp.get('bitmessagesettings', {}).pop('apipassword', None)


def _basic(user, password):
    token = base64.b64encode(
        ('%s:%s' % (user, password)).encode('utf-8')).decode('ascii')
    return 'Basic ' + token


def test_correct_credentials_accepted(api_credentials):
    assert _request(_basic('apiuser', 'p4ss:w0rd')) == 200


def test_wrong_password_rejected(api_credentials):
    assert _request(_basic('apiuser', 'wrong')) == 401


def test_rejection_is_still_throttled(api_credentials):
    """
    The brake survived the Phase 6.9 rewrite, in a form that does not cost
    the serve thread anything.

    It used to be time.sleep(2) inside the handler, asserted here as
    "every failed attempt costs the caller a couple of seconds". That is a
    real defence -- the API speaks HTTP Basic over plaintext -- but
    serve_forever handles one request at a time, so five bad requests cost
    20 s of total API availability. It is now a per-source failure counter
    that refuses with 429 and returns immediately.

    Asserted here as well as in test_api_stalled_client.py so that removing
    the throttle fails a test in the file about credential hardening, which
    is where someone would look.
    """
    api_module.reset_auth_failures()
    # The failure is counted first, then the throttle consulted, so the
    # ALLOWANCE-th bad attempt is itself the one refused.
    for _ in range(api_module.AUTH_FAILURE_ALLOWANCE - 1):
        assert _request(_basic('apiuser', 'wrong')) == 401

    assert _request(_basic('apiuser', 'wrong')) == 429, (
        'repeated bad credentials from one source are no longer refused')
    assert not api_credentials, (
        'the throttle is being paid in sleep() on the serve thread again')

    # ...and the throttle must never lock out a caller who is right. The
    # check runs after authentication precisely so this holds: all local
    # processes share the key '127.0.0.1', so checking first meant one
    # stale-password cron job locked the operator out of the daemon's only
    # control surface.
    assert _request(_basic('apiuser', 'p4ss:w0rd')) == 200, (
        'correct credentials were refused because another caller from the '
        'same address had been failing')


def test_wrong_username_rejected(api_credentials):
    assert _request(_basic('someoneelse', 'p4ss:w0rd')) == 401


def test_missing_authorization_rejected(api_credentials):
    assert _request() == 401


@pytest.mark.parametrize('header', [
    'Basic',                       # no token at all -> IndexError
    'Basic !!!not-base64!!!',      # binascii.Error (a ValueError)
    'Basic ' + base64.b64encode(b'\xff\xfe').decode(),   # not UTF-8
    'Basic ' + base64.b64encode(b'nocolon').decode(),    # no ':' separator
])
def test_malformed_authorization_is_rejected_not_crashed(
        api_credentials, header):
    """A malformed header must be 401, never a 500 from an uncaught error"""
    assert _request(header) == 401


def test_credentials_are_compared_in_constant_time():
    """A plain == over plaintext HTTP is a timing oracle on the password"""
    with open(api_module.__file__) as src:
        source = src.read()
    assert 'hmac.compare_digest' in source


# --------------------------------------------------------------------------- #
# defusedxml network gate                                                      #
# --------------------------------------------------------------------------- #
def test_api_refuses_non_loopback_without_defusedxml(monkeypatch, caplog):
    monkeypatch.setattr(api_module, 'HAVE_DEFUSEDXML', False)
    config.setTemp('bitmessagesettings', 'apiinterface', '0.0.0.0')  # nosec B104
    config.setTemp('bitmessagesettings', 'apiport', '8442')
    try:
        # returns immediately instead of binding an unprotected parser
        api_module.singleAPI().run()
    finally:
        config._temp.get('bitmessagesettings', {}).pop('apiinterface', None)
        config._temp.get('bitmessagesettings', {}).pop('apiport', None)
    assert 'defusedxml' in caplog.text


def test_defusedxml_is_available_here():
    """It is a hard dependency since Phase 3; the gate is a backstop"""
    assert api_module.HAVE_DEFUSEDXML


# --------------------------------------------------------------------------- #
# Daemon file permissions                                                      #
# --------------------------------------------------------------------------- #
@pytest.mark.slow
@pytest.mark.skipif(
    sys.platform.startswith('win'), reason='POSIX file modes')
def test_daemon_mode_creates_private_files(tmp_path):
    """daemonize() used to os.umask(0): messages.dat (decrypted messages
    *and* private keys) was created 644 and knownnodes.dat 666."""
    home = tmp_path / 'bmhome'
    home.mkdir()
    env = dict(os.environ, BITMESSAGE_HOME=str(home))
    subprocess.run(  # nosec B603
        [sys.executable, os.path.join(REPO_ROOT, 'src', 'bitmessagemain.py'),
         '-d', '-t'],
        cwd=REPO_ROOT, env=env, timeout=180,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = 90
    lock = home / 'singleton.lock'
    while deadline and not (home / 'messages.dat').exists():
        import time
        time.sleep(1)
        deadline -= 1
    try:
        for name in ('keys.dat', 'messages.dat', 'knownnodes.dat'):
            path = home / name
            if not path.exists():
                continue
            mode = stat.S_IMODE(os.stat(path).st_mode)
            assert not mode & (stat.S_IRWXG | stat.S_IRWXO), (
                '%s is group/world accessible: %o' % (name, mode))
    finally:
        # A detached `-d -t` daemon does not reliably answer SIGTERM: two
        # of these were observed still alive 19 minutes after one, and
        # only SIGKILL ended them. The old cleanup sent SIGTERM, slept 5s
        # and assumed, so every run of the slow suite leaked a daemon --
        # enough of them that the bootstrap servers start answering
        # "Too many connections from your IP" and `bitmessagemain.py -t`
        # can no longer complete on this host. Escalate and verify.
        import signal
        import time
        try:
            pid = int(lock.read_text().strip())
        except Exception:  # noqa  (no lock file: nothing to clean up)
            pid = None
        if pid:
            for sig, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, 3)):
                try:
                    os.kill(pid, sig)
                except OSError:
                    break  # already gone
                for _ in range(grace * 2):
                    time.sleep(0.5)
                    try:
                        os.kill(pid, 0)
                    except OSError:
                        break
                else:
                    continue
                break


# --------------------------------------------------------------------------- #
# disseminatePubkey: object parsing and PoW target                            #
# --------------------------------------------------------------------------- #
def _pubkey_object(expires=None, object_type=1, stream=b'\x01'):
    """A protocol-v3 object header plus some pubkey-shaped body"""
    import time as _time
    from struct import pack
    expires = expires or int(_time.time()) + 28 * 24 * 3600
    return (pack('>Q', expires) + pack('>I', object_type)
            + b'\x02' + stream + b'\x00\x00\x00\x01'
            + b'\x11' * 64 + b'\x22' * 64)


def test_pubkey_stream_is_read_with_the_canonical_parser():
    """The hand-rolled reader predated the v3 object header.

    It skipped the time field but not the 4-byte object type, and its
    "8 byte time?" test compared a bytes slice with a str literal, which
    is always False on Python 3 — so the stream number came out as
    garbage (161 was measured) and the object was announced on a stream
    nobody serves.
    """
    import protocol
    payload = b'\x00' * 8 + _pubkey_object()        # prepend a nonce
    object_type, stream, _ = protocol.decodeObjectParameters(payload)
    assert object_type == protocol.OBJECT_PUBKEY
    assert stream == 1


def test_pubkey_pow_target_matches_the_network_check():
    """PoW was done with ttl=0, i.e. an easier target than peers require.

    getTarget/isProofOfWorkSufficient must agree, or every disseminated
    pubkey is rejected by the network while looking fine locally.
    """
    import time as _time
    from struct import pack

    import defaults
    import proofofwork
    import protocol

    body = _pubkey_object()
    expires, = __import__('struct').unpack('>Q', body[:8])
    ttl = expires - int(_time.time())
    api_target = proofofwork.getTarget(
        len(body), ttl,
        defaults.networkDefaultProofOfWorkNonceTrialsPerByte,
        defaults.networkDefaultPayloadLengthExtraBytes)

    # what protocol.isProofOfWorkSufficient will demand of the same object
    full = pack('>Q', 0) + body
    network_target = 2 ** 64 // (
        defaults.networkDefaultProofOfWorkNonceTrialsPerByte * (
            len(full) + defaults.networkDefaultPayloadLengthExtraBytes
            + ((ttl * (len(full)
                       + defaults.networkDefaultPayloadLengthExtraBytes))
               // (2 ** 16))))
    assert api_target == network_target
    # the old ttl=0 target was strictly easier, which is the bug
    old_target = proofofwork.getTarget(
        len(body), 0,
        defaults.networkDefaultProofOfWorkNonceTrialsPerByte,
        defaults.networkDefaultPayloadLengthExtraBytes)
    assert old_target > network_target
    assert protocol is not None


# --------------------------------------------------------------------------- #
# Parameter validation and reachable error codes                              #
# --------------------------------------------------------------------------- #
def test_as_number_coerces_numeric_strings():
    """py2 multiplied strings by repetition: '2' became 2222222222"""
    coerce = api_module.BMRPCDispatcher._as_number
    assert coerce('2', 'x') == 2
    assert coerce(2, 'x') == 2
    assert coerce(2.5, 'x') == 2.5


@pytest.mark.parametrize('bad', ['abc', None, [], {}, 'two'])
def test_as_number_rejects_non_numbers(bad):
    with pytest.raises(api_module.APIError) as caught:
        api_module.BMRPCDispatcher._as_number(bad, 'totalDifficulty')
    assert caught.value.faultCode == 28
    assert 'totalDifficulty' in caught.value.faultString


def test_arity_check_sees_through_the_legacy_wrapper():
    """The json wrapper is a bare *args closure.

    ``func.__code__.co_argcount`` on it is 0, so every wrong-arity
    message under the legacy variant claimed the command "takes at most
    0 parameters". functools.wraps + inspect.signature reports the real
    handler's parameters instead.
    """
    import functools
    import inspect

    def handler(self, first, second, third=None):
        """a stand-in for an API command"""

    @functools.wraps(handler)
    def wrapper(*args):
        return handler(*args)

    positional = [
        parameter
        for parameter in inspect.signature(wrapper).parameters.values()
        if parameter.kind in (
            parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    ][1:]
    assert len(positional) == 3
    assert len([p for p in positional if p.default is p.empty]) == 2


def test_legacy_wrapper_is_introspectable():
    """The real handlers must carry __wrapped__ under the legacy variant"""
    with open(api_module.__file__) as src:
        source = src.read()
    assert '@functools.wraps(func)' in source
    assert 'func.__code__.co_argcount' not in source


def test_delete_address_reports_a_missing_address():
    """remove_section() returns False, it never raises: error 13 was dead"""
    dispatcher = api_module.BMRPCDispatcher()
    dispatcher._method = 'deleteAddress'   # set by _handle_request normally
    with pytest.raises(api_module.APIError) as caught:
        dispatcher.HandleDeleteAddress('BM-2cWy7cvHoq3f1rYMerRJp8PT653jjSuEdY')
    assert caught.value.faultCode == 13


def test_leave_chan_distinguishes_unknown_from_not_a_chan():
    """safeGetBoolean is False for an absent section too"""
    dispatcher = api_module.BMRPCDispatcher()
    dispatcher._method = 'leaveChan'
    with pytest.raises(api_module.APIError) as caught:
        dispatcher.HandleLeaveChan('BM-2cWy7cvHoq3f1rYMerRJp8PT653jjSuEdY')
    assert caught.value.faultCode == 13
