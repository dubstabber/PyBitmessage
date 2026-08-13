"""
Regression tests for the NODE_SSL TLS transport (Phase 2).

The production recipe is an *anonymous* TLS 1.2 handshake:
``AECDH-AES256-SHA@SECLEVEL=0`` over the secp256k1 curve, no certificates
(Bitmessage authenticates at the message layer). The context purposes in
``tls.py`` were inverted, so on Python >= 3.10 -- where
``create_default_context`` returns side-locked
``PROTOCOL_TLS_CLIENT``/``PROTOCOL_TLS_SERVER`` contexts -- every NODE_SSL
connection failed at ``wrap_socket``.

These tests build contexts with the exact ``state_tls_init`` recipe and
drive a real loopback handshake to prove the corrected purposes negotiate
``TLSv1.2`` end to end on this OpenSSL build.
"""
import socket
import ssl
import threading

import pytest

from network.tls import sslProtocolCiphers, TLSDispatcher

pytestmark = pytest.mark.network


def _context(server_side):
    """Rebuild tls.TLSDispatcher.state_tls_init's context recipe."""
    context = ssl.create_default_context(
        purpose=ssl.Purpose.CLIENT_AUTH
        if server_side else ssl.Purpose.SERVER_AUTH)
    context.set_ciphers(sslProtocolCiphers)
    context.set_ecdh_curve("secp256k1")
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


def test_context_purposes_produce_correct_side():
    """The server context must be a server context and vice versa."""
    server_ctx = _context(server_side=True)
    client_ctx = _context(server_side=False)
    assert server_ctx.protocol == ssl.PROTOCOL_TLS_SERVER
    assert client_ctx.protocol == ssl.PROTOCOL_TLS_CLIENT


def test_anonymous_tls12_loopback_handshake():
    """A full loopback handshake must negotiate TLSv1.2 with the anon suite."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    host, port = listener.getsockname()

    results = {}

    def serve():
        raw, _ = listener.accept()
        try:
            tls = _context(server_side=True).wrap_socket(
                raw, server_side=True, do_handshake_on_connect=True)
            results["server_version"] = tls.version()
            results["server_cipher"] = tls.cipher()[0]
            results["echo"] = tls.recv(16)
            tls.sendall(b"pong")
            tls.close()
        except Exception as exc:  # noqa: BLE001
            results["server_error"] = repr(exc)

    server_thread = threading.Thread(target=serve)
    server_thread.start()
    try:
        raw = socket.create_connection((host, port), timeout=10)
        tls = _context(server_side=False).wrap_socket(
            raw, server_side=False, do_handshake_on_connect=True)
        client_version = tls.version()
        client_cipher = tls.cipher()[0]
        tls.sendall(b"ping")
        reply = tls.recv(16)
        tls.close()
    finally:
        server_thread.join(timeout=10)
        listener.close()

    assert "server_error" not in results, results.get("server_error")
    assert client_version == "TLSv1.2"
    assert results["server_version"] == "TLSv1.2"
    assert client_cipher == "AECDH-AES256-SHA"
    assert results["server_cipher"] == "AECDH-AES256-SHA"
    assert results["echo"] == b"ping"
    assert reply == b"pong"


def test_no_dead_wrap_socket_branch():
    """The removed-in-3.12 ssl.wrap_socket must not be referenced anymore."""
    import network.tls as tls_mod
    import inspect

    source = inspect.getsource(tls_mod)
    assert "ssl.wrap_socket" not in source
    assert "PROTOCOL_SSLv23" not in source


# --- The write buffer must be flushed *before* the socket is wrapped ---------
#
# On Python 2 ``ssl.wrap_socket`` left the original socket usable, so
# ``state_tls_init`` could wrap while the cleartext verack was still sitting in
# ``write_buf`` and let asyncore flush it afterwards through ``self.socket``.
#
# On Python 3 ``SSLContext.wrap_socket`` *detaches* the socket it is handed:
# ``self.socket.fileno()`` becomes -1 and every later raw send/recv raises
# ``EBADF``. ``EBADF`` is in this asyncore fork's ``_DISCONNECTED`` set, so the
# error is swallowed and the connection is closed with no ``close_reason`` --
# the verack is never sent, the peer times out, and NO outbound NODE_SSL
# connection ever reaches ``connection_fully_established``.


def test_wrap_socket_detaches_the_original_socket():
    """Characterize the Python 3 semantic that makes the ordering matter."""
    import errno

    import network.asyncore_pollchoose as asyncore

    left, right = socket.socketpair()
    try:
        assert left.fileno() != -1
        wrapped = _context(server_side=False).wrap_socket(
            left, server_side=False, do_handshake_on_connect=False)
        # The raw socket object has been detached; the fd now belongs to the
        # SSL socket.
        assert left.fileno() == -1
        assert wrapped.fileno() != -1

        with pytest.raises(OSError) as excinfo:
            left.send(b"verack")
        assert excinfo.value.errno == errno.EBADF
        # ... and asyncore treats that as a clean disconnect, which is why the
        # failure was silent.
        assert errno.EBADF in asyncore._DISCONNECTED
    finally:
        left.close()
        right.close()


class _FakeTLSConnection(TLSDispatcher):
    """Minimal stand-in exposing just what ``state_tls_init`` touches."""

    def __init__(self, sock, server_side=False):
        TLSDispatcher.__init__(self, sock=sock, server_side=server_side)
        self.socket = sock
        self.read_buf = bytearray()
        self.write_buf = bytearray()
        self.expectBytes = 0
        self.fullyEstablished = False
        self.state = "tls_init"

    def set_state(self, state_str, length=0, expectBytes=0):
        self.state = state_str
        self.expectBytes = expectBytes


def test_state_tls_init_defers_wrapping_until_write_buffer_is_flushed():
    """With a pending verack, state_tls_init must not wrap the socket yet."""
    left, right = socket.socketpair()
    conn = _FakeTLSConnection(left)
    try:
        conn.write_buf.extend(b"\x00" * 24)  # an unflushed verack

        assert conn.state_tls_init() is False
        # Nothing was wrapped, so the raw socket is still usable and asyncore
        # can still flush the verack in the clear.
        assert conn.sslSocket is None
        assert conn.tlsStarted is False
        assert left.fileno() != -1
        assert conn.state == "tls_init"
        left.send(b"still usable")

        # Once the buffer drains, the upgrade proceeds.
        del conn.write_buf[:]
        assert conn.state_tls_init() is False
        assert conn.sslSocket is not None
        assert conn.tlsStarted is True
        assert conn.state == "tls_handshake"
    finally:
        left.close()
        right.close()


def test_socket_is_never_wrapped_with_data_still_buffered():
    """The invariant that keeps raw I/O off a detached socket."""
    left, right = socket.socketpair()
    conn = _FakeTLSConnection(left)
    try:
        conn.write_buf.extend(b"pending")
        conn.state_tls_init()
        # If it wrapped here, write_buf would be flushed through a detached
        # socket and silently dropped.
        assert not (conn.tlsStarted and conn.write_buf)
    finally:
        left.close()
        right.close()
