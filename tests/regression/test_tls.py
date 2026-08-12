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

from network.tls import sslProtocolCiphers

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
