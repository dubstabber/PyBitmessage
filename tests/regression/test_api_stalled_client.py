"""
Phase 6.9 -- one stalled or unauthenticated client must not wedge the API.

``StoppableRPCServer.serve_forever`` loops on ``self.handle_request()``:
one request at a time, no threading mixin.
``BaseHTTPRequestHandler`` sets no ``timeout``, and
``socket.getdefaulttimeout()`` is None (nothing in ``src`` calls
``setdefaulttimeout``), so ``rfile.readline()`` blocks forever. And every
rejected request slept twice -- ``time.sleep(2)`` in
``APIAuthenticateClient`` plus ``time.sleep(2)`` in ``do_POST`` -- both on
the single serve thread.

Measured against a live daemon before the fix:

* one raw socket sending ``POST / HTTP/1.1\\r\\nHost: x\\r\\n`` and then
  nothing blocked an authenticated ``helloWorld`` for the full 20 s client
  window, recovering in 1 ms when the attacker socket closed;
* five concurrent unauthenticated POSTs returned 401 at 4.00 / 8.00 /
  12.00 / 16.00 / 20.01 s -- perfectly serial, 4.00 s each.

``do_POST`` also read the entire ``content-length`` body *before* calling
``APIAuthenticateClient``.

Scoped honestly, per the adversarial review: the API is **off by default**
(``apienabled`` is absent from ``src/default.ini``, so ``safeGetBoolean``
returns False) and binds ``127.0.0.1``. This is a local-process or
browser-amplification vector, not a remote one; it is High only in an
off-loopback configuration. The indefinite wedge is not browser-reachable
(no plain-HTTP streaming request bodies, plus Chromium's local-network
gating); the 4-seconds-per-request amplification is.

**The sleeps are the only brute-force throttle** on credentials sent over
plaintext HTTP -- ``docs/modernization/04-protocol-and-api.md`` already
flagged them as a self-DoS lever. So this does not delete them: it moves
the cost off the serve loop and keeps a per-source penalty, and asserts the
throttle still exists so a later change cannot quietly remove it.

``tests/regression/test_api_liveness.py`` already pins "The API must never
be able to block forever" -- but only for internal handlers, never for a
hostile client. This closes the half that was never tested.
"""
import base64
import socket
import threading
import time

import pytest

import api as api_module
from bmconfigparser import config

CREDENTIALS = ('probeuser', 'probepass')


@pytest.fixture
def api_server(monkeypatch):
    """A real StoppableRPCServer on a throwaway port, served in a thread."""
    for option, value in (
            ('apivariant', 'legacy'),
            ('apiusername', CREDENTIALS[0]),
            ('apipassword', CREDENTIALS[1]),
            ('apiinterface', '127.0.0.1'),
    ):
        monkeypatch.setitem(
            config._sections['bitmessagesettings'], option, value)
    monkeypatch.setattr(api_module, 'sql_ready', threading.Event())
    api_module.sql_ready.set()
    api_module.reset_auth_failures()

    server, port = api_module.build_rpc_server('127.0.0.1', 0)
    server.register_function(lambda: 'pong', 'ping')

    stop = threading.Event()

    def serve():
        while not stop.is_set():
            server.handle_request()

    server.timeout = 0.2  # so the serve loop notices `stop`
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        stop.set()
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                pass
        except OSError:
            pass
        thread.join(5)
        server.server_close()


def call(port, method='ping', auth=CREDENTIALS, timeout=20):
    """One XML-RPC POST, returning (status, elapsed)."""
    body = (
        "<?xml version='1.0'?><methodCall><methodName>%s</methodName>"
        "<params></params></methodCall>" % method).encode()
    headers = [
        'POST / HTTP/1.1',
        'Host: 127.0.0.1',
        'Content-Type: text/xml',
        'Content-Length: %d' % len(body),
    ]
    if auth:
        token = base64.b64encode(
            ('%s:%s' % auth).encode()).decode()
        headers.append('Authorization: Basic %s' % token)
    request = ('\r\n'.join(headers) + '\r\n\r\n').encode() + body

    started = time.monotonic()
    with socket.create_connection(('127.0.0.1', port), timeout=timeout) as sock:
        sock.sendall(request)
        sock.settimeout(timeout)
        try:
            response = sock.recv(4096)
        except socket.timeout:
            response = b''
    return response, time.monotonic() - started


def test_a_legitimate_call_still_works(api_server):
    """Characterisation before anything else."""
    response, _ = call(api_server)
    assert b'200' in response.split(b'\r\n')[0], response[:200]
    assert b'pong' in response


def test_a_half_open_client_does_not_block_a_real_one(api_server):
    """
    The headline. One socket that sends partial headers and then nothing
    used to hold the single serve thread forever -- the whole API, for
    every caller, until the attacker chose to disconnect.
    """
    stalled = socket.create_connection(('127.0.0.1', api_server), timeout=5)
    try:
        stalled.sendall(b'POST / HTTP/1.1\r\nHost: x\r\n')  # no blank line
        time.sleep(0.3)

        response, elapsed = call(api_server, timeout=60)

        assert b'pong' in response, (
            'the stalled client wedged the API: %r' % response[:200])
        # Bounded, not eliminated: the server is single-threaded by design,
        # so the honest contract is "recovers within the handler timeout",
        # not "is unaffected". Before the fix there was no bound at all --
        # it waited as long as the attacker cared to hold the socket.
        assert elapsed < api_module.BMXMLRPCRequestHandler.timeout + 10, (
            'the real call waited %.1fs behind a stalled client' % elapsed)
    finally:
        stalled.close()


def test_the_handler_has_a_socket_timeout():
    """
    socketserver honours a `timeout` class attribute on the handler.
    Without one, rfile.readline() blocks forever and no amount of care
    elsewhere helps.
    """
    assert api_module.BMXMLRPCRequestHandler.timeout, (
        'BMXMLRPCRequestHandler has no timeout; a half-open connection can '
        'hold the serve loop indefinitely')
    assert api_module.BMXMLRPCRequestHandler.timeout <= 60


def test_unauthenticated_requests_do_not_serialise_on_the_serve_loop(
        api_server):
    """
    Five concurrent bad-credential POSTs used to take 4.00 s each,
    perfectly serial: 20 s of wall clock during which the API answered
    nobody. The throttle must not be paid on the serve thread.
    """
    results = []
    lock = threading.Lock()

    def attempt():
        response, elapsed = call(
            api_server, auth=('wrong', 'wrong'), timeout=30)
        with lock:
            results.append((response, elapsed))

    threads = [threading.Thread(target=attempt) for _ in range(5)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(40)
    total = time.monotonic() - started

    assert len(results) == 5, 'a request never came back'
    for response, _ in results:
        status = response.split(b'\r\n')[0]
        # 401 for the first few, then 429 once the throttle engages. Both
        # are immediate rejections; what matters is that neither is paid
        # for with serve-thread time.
        assert b'401' in status or b'429' in status, response[:120]
    # Measured at ~0.004 s at HEAD. 10 s was ~2800x loose: a restored
    # time.sleep(2) still passed it in 6.10 s, because the throttle caps
    # the number of sleeps at AUTH_FAILURE_ALLOWANCE. 2 s still leaves
    # ~500x headroom and does catch that mutation.
    assert total < 2, (
        'five rejected requests took %.2fs; they used to cost 4s each on '
        'the serve thread, serialised' % total)


def test_a_bad_password_is_still_throttled():
    """
    Assert the throttle exists, so 'move the sleep off the serve loop'
    cannot silently become 'delete the only brute-force defence'. The API
    speaks plaintext HTTP Basic; unlimited attempt rate is not acceptable
    just because the wedge is fixed.
    """
    api_module.reset_auth_failures()
    peer = '203.0.113.9'

    for _ in range(api_module.AUTH_FAILURE_ALLOWANCE):
        assert not api_module.should_throttle(peer)
        api_module.record_auth_failure(peer)

    assert api_module.should_throttle(peer), (
        'repeated bad credentials from one source are no longer throttled')


def test_a_successful_login_clears_the_penalty():
    """A user who mistypes twice then succeeds must not stay penalised."""
    api_module.reset_auth_failures()
    peer = '203.0.113.10'
    for _ in range(api_module.AUTH_FAILURE_ALLOWANCE):
        api_module.record_auth_failure(peer)
    assert api_module.should_throttle(peer)

    api_module.clear_auth_failures(peer)
    assert not api_module.should_throttle(peer)


def test_the_failure_table_is_bounded():
    """
    It is keyed by peer address, and on a non-loopback bind that is
    attacker-chosen. An unbounded dict would trade a wedge for a leak.
    """
    api_module.reset_auth_failures()
    for n in range(api_module.AUTH_FAILURE_MAX_SOURCES * 3):
        api_module.record_auth_failure('198.51.100.%d' % (n % 256) + ':%d' % n)
    assert len(api_module._auth_failures) <= \
        api_module.AUTH_FAILURE_MAX_SOURCES


def test_an_absent_content_length_is_rejected(api_server):
    """
    do_POST did `int(self.headers["content-length"])` with no guard, and
    read the whole body before authenticating. A request with no
    content-length must be refused, not raise inside the handler.
    """
    request = (b'POST / HTTP/1.1\r\nHost: 127.0.0.1\r\n'
               b'Content-Type: text/xml\r\n\r\n')
    with socket.create_connection(('127.0.0.1', api_server), timeout=10) as s:
        s.sendall(request)
        s.settimeout(10)
        response = s.recv(4096)
    assert response.startswith(b'HTTP/1.'), response[:120]
    assert b'411' in response.split(b'\r\n')[0] \
        or b'400' in response.split(b'\r\n')[0], response[:120]


def test_an_oversized_content_length_is_rejected_without_allocating(
        api_server):
    """
    A declared 10 GB body must be refused up front rather than read into a
    list of chunks.
    """
    request = (b'POST / HTTP/1.1\r\nHost: 127.0.0.1\r\n'
               b'Content-Type: text/xml\r\n'
               b'Content-Length: 10000000000\r\n\r\n')
    started = time.monotonic()
    with socket.create_connection(('127.0.0.1', api_server), timeout=10) as s:
        s.sendall(request)
        s.settimeout(10)
        response = s.recv(4096)
    assert b'413' in response.split(b'\r\n')[0], response[:120]
    assert time.monotonic() - started < 5


def test_the_api_still_answers_after_all_of_that(api_server):
    """The serve loop must survive every rejection above."""
    response, _ = call(api_server)
    assert b'pong' in response
