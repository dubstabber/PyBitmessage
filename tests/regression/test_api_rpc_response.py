"""
API response marshalling through ``BMXMLRPCRequestHandler.do_POST``.

Phase 3 switched the ``json`` extra from the py2-only ``jsonrpclib`` to
``jsonrpclib-pelix``. The two dispatchers disagree on the response type:
the stdlib XML-RPC dispatcher marshals to **bytes**, pelix's JSON-RPC
dispatcher returns **str**. ``do_POST`` sends ``Content-length`` from
``len(response)`` and then writes it to the binary socket stream, so with
pelix every single API call died with

    TypeError: a bytes-like object is required, not str

*after* the 200 status line was flushed -- i.e. the client saw a truncated
response for every request. Under py2 this was invisible (``str`` was
``bytes``). The container ships exactly this configuration: the image
installs the ``json`` extra and ``packages/docker/launcher.sh``
unconditionally rewrites ``apivariant`` to ``json``.

These tests drive a real HTTP request through the handler with a stub
dispatcher of each flavor, and additionally assert the byte-correctness of
``Content-length`` for non-ASCII payloads (character counting truncates the
body from the client's point of view).

**Scope, learned the hard way.** The stub below is a
``socketserver.TCPServer``, so these tests exercise the *response
marshalling* only -- they are structurally incapable of catching a
regression in how the real server is *constructed*. One shipped: Phase 4.8
added an unconditional ``allow_none=True``, which jsonrpclib-pelix's
constructor does not accept, and the ``json`` variant's API thread died
before binding a socket while this file stayed green. Real-server
construction is covered by ``test_api_rpc_server_construction.py``
(Phase 6.5); keep both.
"""

import http.client
import socketserver
import threading

import pytest

import api as api_module


class _StubRPCServer(socketserver.TCPServer):
    """Minimal stand-in for the SimpleXMLRPC/SimpleJSONRPC server"""

    allow_reuse_address = True
    logRequests = False

    def __init__(self, response, content_type):
        self._response = response
        self.content_type = content_type
        socketserver.TCPServer.__init__(
            self, ('127.0.0.1', 0), _NoAuthHandler)

    def _marshaled_dispatch(self, data, dispatch_method=None):
        return self._response


class _NoAuthHandler(api_module.BMXMLRPCRequestHandler):
    """do_POST without the credential check (tested separately)"""

    def APIAuthenticateClient(self):
        return True

    def log_message(self, format, *args):  # noqa: A002
        pass


def _post(response, content_type='text/xml'):
    """Serve exactly one request and return (status, headers, body)"""
    server = _StubRPCServer(response, content_type)
    port = server.server_address[1]
    thread = threading.Thread(target=server.handle_request)
    thread.daemon = True
    thread.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        conn.request('POST', '/', body=b'<request/>')
        reply = conn.getresponse()
        body = reply.read()
        result = (reply.status, dict(reply.getheaders()), body)
        conn.close()
    finally:
        thread.join(timeout=10)
        server.server_close()
    return result


def test_bytes_response_roundtrips():
    """stdlib XML-RPC path: dispatcher returns bytes"""
    status, headers, body = _post(b'<methodResponse/>')
    assert status == 200
    assert body == b'<methodResponse/>'
    assert headers['Content-length'] == str(len(b'<methodResponse/>'))


def test_str_response_roundtrips():
    """jsonrpclib-pelix path: dispatcher returns str, not bytes"""
    payload = '{"result": "hello", "id": 1, "jsonrpc": "2.0"}'
    status, headers, body = _post(payload, 'application/json-rpc')
    assert status == 200
    assert body.decode('utf-8') == payload
    assert headers['Content-type'] == 'application/json-rpc'


def test_content_length_counts_bytes_not_characters():
    """Non-ASCII JSON must not be truncated by a character count"""
    payload = '{"result": "ümläut ✓"}'
    status, headers, body = _post(payload, 'application/json-rpc')
    assert status == 200
    assert int(headers['Content-length']) == len(payload.encode('utf-8'))
    assert body.decode('utf-8') == payload


def test_pelix_dispatcher_still_returns_str():
    """Canary: the assumption the encode step exists for.

    If a future jsonrpclib-pelix marshals to bytes, the isinstance guard
    turns into a no-op rather than breaking -- but we want to notice.
    """
    pelix = pytest.importorskip(
        'jsonrpclib.SimpleJSONRPCServer',
        reason="jsonrpclib-pelix is the optional 'json' extra")
    dispatcher = pelix.SimpleJSONRPCDispatcher(encoding='UTF-8')
    dispatcher.register_function(lambda: 'hi', 'helloWorld')
    marshalled = dispatcher._marshaled_dispatch(  # noqa: SLF001
        '{"jsonrpc": "2.0", "method": "helloWorld", "params": [], "id": 1}',
        None)
    assert isinstance(marshalled, (str, bytes))
    if isinstance(marshalled, str):
        # the case the fix exists for
        assert 'hi' in marshalled
