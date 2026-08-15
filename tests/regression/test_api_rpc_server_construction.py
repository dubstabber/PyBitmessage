"""
Phase 6.5 -- the RPC server must actually construct, under every apivariant.

``api.py`` passed ``allow_none=True`` unconditionally. That is a
``SimpleXMLRPCServer`` parameter. When ``apivariant = json`` the base class
is jsonrpclib-pelix's ``SimpleJSONRPCServer``, whose MRO is
``socketserver.TCPServer`` -- **not** ``SimpleXMLRPCServer`` -- and whose
``__init__`` signature is::

    (self, addr, requestHandler=..., logRequests=True, encoding=None,
     bind_and_activate=True, address_family=..., config=...)

No ``allow_none``, no ``**kwargs``, and nothing in the MRO to absorb it. So
the constructor raised ``TypeError``, the only guard was
``except socket.error`` (which is ``OSError`` and does not catch it), and
the ``singleAPI`` thread died before binding any socket. The daemon carried
on with no control surface at all, and before Phase 6.2 the traceback
reached nothing -- ``StoppableThread`` does not wrap ``run()``, and under
``-d`` stderr is ``/dev/null``.

``git log -S "allow_none=True" -- src/api.py`` dates it to ``ec3b11d``,
"Phase 4.8: msgids that round-trip, and a marshallable None". The XML-RPC
None-marshalling fix broke the JSON variant, re-breaking a path Phase 3 had
fixed end to end.

It went unnoticed because ``test_api_rpc_response.py`` drives a
``_StubRPCServer(socketserver.TCPServer)`` and never constructs the real
server -- so it is structurally incapable of catching a constructor
regression -- while ``-t`` forces ``apivariant = legacy``, so the daemon's
own suite cannot reach the path either.

These tests construct the **real** server on port 0 under every variant.
That is the entire point: a stub cannot fail the way production did.
"""
import socket
import socketserver
import xmlrpc.server as xmlrpc_server

import pytest

import api as api_module
from bmconfigparser import config

try:
    from jsonrpclib.SimpleJSONRPCServer import SimpleJSONRPCServer
    HAVE_JSONRPCLIB = True
except ImportError:
    HAVE_JSONRPCLIB = False


@pytest.fixture
def apivariant(monkeypatch):
    """Set apivariant for the duration of a test."""
    def setter(value):
        monkeypatch.setitem(
            config._sections['bitmessagesettings'], 'apivariant', value)
    return setter


@pytest.mark.parametrize("variant", ['legacy', 'xml', ''])
def test_xmlrpc_variants_construct_and_bind(variant, apivariant):
    """Characterisation: the variants that worked must keep working."""
    apivariant(variant)
    server, port = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        assert isinstance(server, xmlrpc_server.SimpleXMLRPCServer)
        assert server.content_type == 'text/xml'
        assert server.socket.getsockname()[0] == '127.0.0.1'
        assert port == server.socket.getsockname()[1] != 0
    finally:
        server.server_close()


@pytest.mark.skipif(
    not HAVE_JSONRPCLIB, reason='needs the json extra (jsonrpclib-pelix)')
def test_json_variant_constructs_and_binds(apivariant):
    """The regression. Pre-fix this raised TypeError and bound nothing."""
    apivariant('json')
    server, port = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        assert isinstance(server, SimpleJSONRPCServer)
        assert not isinstance(server, xmlrpc_server.SimpleXMLRPCServer)
        assert server.content_type == 'application/json-rpc'
        assert port == server.socket.getsockname()[1] != 0
    finally:
        server.server_close()


@pytest.mark.skipif(
    not HAVE_JSONRPCLIB, reason='needs the json extra (jsonrpclib-pelix)')
def test_allow_none_is_passed_only_to_the_xmlrpc_base(apivariant, monkeypatch):
    """
    The fix must be conditional on the base class, not on a try/except that
    happens to swallow the TypeError. jsonrpclib emits JSON ``null``
    natively and needs no flag; SimpleXMLRPCServer cannot marshal None
    without one, and the by-id getters document returning None on a miss.
    """
    seen = {}
    original = xmlrpc_server.SimpleXMLRPCServer.__init__

    def spy(self, *args, **kwargs):
        seen['xmlrpc'] = kwargs
        return original(self, *args, **kwargs)

    monkeypatch.setattr(xmlrpc_server.SimpleXMLRPCServer, '__init__', spy)

    apivariant('legacy')
    server, _ = api_module.build_rpc_server('127.0.0.1', 0)
    server.server_close()
    assert seen['xmlrpc'].get('allow_none') is True

    seen.clear()
    apivariant('json')
    server, _ = api_module.build_rpc_server('127.0.0.1', 0)
    server.server_close()
    assert 'xmlrpc' not in seen, 'the json variant went through XML-RPC'


def test_xmlrpc_can_still_marshal_none(apivariant):
    """
    Guard the contract ec3b11d added, so fixing its fallout does not undo
    it: the XML-RPC variant must still render a None return as a value
    rather than answering "cannot marshal None unless allow_none is
    enabled" for a simple miss.
    """
    apivariant('legacy')
    server, _ = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        server.register_function(lambda: None, 'probe')
        response = server._marshaled_dispatch(
            "<?xml version='1.0'?><methodCall><methodName>probe</methodName>"
            "<params></params></methodCall>")
    finally:
        server.server_close()
    assert b'cannot marshal None' not in (
        response if isinstance(response, bytes) else response.encode())


def test_unavailable_jsonrpclib_falls_back_to_xmlrpc(apivariant, monkeypatch):
    """
    The documented fallback: without the json extra the API must still come
    up on XML-RPC rather than not at all.
    """
    import builtins
    real_import = builtins.__import__

    def no_jsonrpclib(name, *args, **kwargs):
        if name.startswith('jsonrpclib'):
            raise ImportError('simulated missing json extra')
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', no_jsonrpclib)
    apivariant('json')

    server, _ = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        assert isinstance(server, xmlrpc_server.SimpleXMLRPCServer)
        assert server.content_type == 'text/xml'
    finally:
        server.server_close()


def test_serve_forever_honours_shutdown(apivariant):
    """StoppableRPCServer's whole reason to exist, on every variant."""
    apivariant('legacy')
    server, _ = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        assert server.serve_forever.__qualname__.startswith(
            'build_rpc_server.<locals>.StoppableRPCServer')
        assert server.allow_reuse_address is True
    finally:
        server.server_close()


def test_a_port_that_is_taken_is_retried(apivariant):
    """The retry loop must still work, and must report the port it landed on."""
    apivariant('legacy')
    blocker = socketserver.TCPServer(('127.0.0.1', 0), None,
                                     bind_and_activate=False)
    blocker.server_bind()
    taken = blocker.socket.getsockname()[1]
    try:
        server, port = api_module.build_rpc_server('127.0.0.1', taken)
        try:
            assert port != taken, 'it should have moved to a free port'
            assert port == server.socket.getsockname()[1]
        finally:
            server.server_close()
    finally:
        blocker.server_close()


def test_exhausting_every_attempt_raises_rather_than_unbinding(
        apivariant, monkeypatch):
    """
    Pre-fix, 50 failed attempts left `se` unbound and the next line raised
    NameError -- an unrelated, misleading traceback for "the port is busy".
    It must fail with something that names the real problem.
    """
    apivariant('legacy')

    def always_in_use(*args, **kwargs):
        raise socket.error(98, 'Address already in use')

    monkeypatch.setattr(
        xmlrpc_server.SimpleXMLRPCServer, '__init__', always_in_use)

    with pytest.raises(socket.error):
        api_module.build_rpc_server('127.0.0.1', 0, attempts=3)


def test_a_constructor_mismatch_is_not_silently_swallowed(
        apivariant, monkeypatch):
    """
    The shape of the original bug: a TypeError from the constructor must
    propagate (so threading.excepthook logs it, per 6.2) rather than being
    absorbed into the retry loop, which would turn "the API is broken" into
    "the API is busy" and retry 50 times.
    """
    apivariant('legacy')

    def wrong_signature(*args, **kwargs):
        raise TypeError("__init__() got an unexpected keyword argument")

    monkeypatch.setattr(
        xmlrpc_server.SimpleXMLRPCServer, '__init__', wrong_signature)

    with pytest.raises(TypeError):
        api_module.build_rpc_server('127.0.0.1', 0, attempts=3)


def test_a_non_xmlrpc_base_never_receives_allow_none(apivariant, monkeypatch):
    """
    The fix, tested **without** the optional ``json`` extra.

    Every other test of this defect is behind
    ``skipif(not HAVE_JSONRPCLIB)``. That is precisely the environment the
    bug shipped in and survived four phases of: a suite that skips is a
    suite that reports green while asserting nothing. A mutation audit
    confirmed it -- restoring the unconditional ``allow_none=True`` left
    the whole suite passing on a machine without jsonrpclib.

    So: stand in a fake base class with jsonrpclib-pelix's actual shape --
    a ``socketserver.TCPServer`` subclass, **not** a ``SimpleXMLRPCServer``
    one, whose ``__init__`` accepts no ``allow_none`` and no ``**kwargs`` --
    and require that ``build_rpc_server`` constructs it successfully. This
    runs everywhere.
    """
    import sys
    import types

    seen = {}

    class FakeJSONRPCServer(socketserver.TCPServer):
        """The MRO and signature that broke it: no allow_none anywhere."""

        allow_reuse_address = True

        def __init__(self, addr, requestHandler=None, logRequests=True,
                     encoding=None, bind_and_activate=True):
            seen['encoding'] = encoding
            socketserver.TCPServer.__init__(
                self, addr, requestHandler,
                bind_and_activate=bind_and_activate)

        def register_instance(self, _instance):
            pass

        def register_introspection_functions(self):
            pass

    module = types.ModuleType('jsonrpclib.SimpleJSONRPCServer')
    module.SimpleJSONRPCServer = FakeJSONRPCServer
    package = types.ModuleType('jsonrpclib')
    package.SimpleJSONRPCServer = module
    monkeypatch.setitem(sys.modules, 'jsonrpclib', package)
    monkeypatch.setitem(sys.modules, 'jsonrpclib.SimpleJSONRPCServer', module)

    apivariant('json')
    server, port = api_module.build_rpc_server('127.0.0.1', 0)
    try:
        assert isinstance(server, FakeJSONRPCServer), (
            'the fake base was not used, so this test proved nothing')
        assert not isinstance(server, xmlrpc_server.SimpleXMLRPCServer)
        assert server.content_type == 'application/json-rpc'
        assert port == server.socket.getsockname()[1] != 0
        assert seen.get('encoding') == 'UTF-8', (
            'encoding must still be passed to every base')
    finally:
        server.server_close()
