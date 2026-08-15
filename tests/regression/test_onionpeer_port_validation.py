"""
Phase 6.4 -- a peer must not be able to kill the network thread with a
port number.

``class_objectProcessor.processonion`` decoded ``port`` from an
attacker-supplied onionpeer object as a raw varint and handed it straight
to ``knownnodes.addKnownNode``, which validates stream membership and
``maxnodes`` and nothing else. ``network/bmobject.py:checkObjectByType`` has
no case for ``OBJECT_ONIONPEER`` (0x746f72), so the object arrives after
only PoW, expiry and stream checks -- and the network relays it on the
attacker's behalf.

Reproduced: a crafted body puts ``Peer(host='8.8.8.8', port=2**64-1)`` into
``knownNodes[1]``, ``json_serialize_knownnodes`` writes it to
``knownnodes.dat``, and ``json_deserialize_knownnodes`` reads it back
unvalidated. It survives restarts, up to the 28-day age-out.

What it costs, on the default direct-connect configuration:
``connectionpool.loop()`` constructs ``TCPConnection(chosen)``, whose
``__init__`` calls ``connect()`` -> ``socket.connect_ex((host, 2**64-1))``
-> ``OverflowError: connect_ex(): port must be 0-65535``. **OverflowError
is not an OSError**, and the ``except socket.error`` in ``loop()`` is
exactly ``OSError`` -- so it escapes, ``BMNetworkThread.run`` re-raises, and
the Asyncore thread is gone permanently. The process keeps answering the
API while it has been off the network for days. Before Phase 6.2 nothing
was logged either.

Two more paths reach the same poison, confirmed by measurement here:
``connect_ex(('x.onion', 2**64-1))`` raises too (the port range is checked
before name resolution), and ``protocol.assembleAddrMessage`` does
``pack('>H', peer.port)``, which raises ``struct.error`` -- also not an
OSError -- for whichever connection happens to sample the poisoned peer.

Phase 4.5 hardened ``checkIPAddress`` against this same payload's *host*
field (PLAN.md:247). The port on the same payload was left alone.
"""
import io
import struct

import pytest

import protocol
import state
from addresses import encodeVarint
from class_objectProcessor import objectProcessor
from network import knownnodes
from network.node import Peer

pytestmark = pytest.mark.network

V2_ONION = 'quzwelsuziwqgpt2.onion'
V3_ONION = (
    'pzhdfe7jraknpj2qgu5cz2u3i4deuyfwmonvzu5i3nyw4t4bmg7o5pad.onion')


def onionpeer_object(host, port, stream=1, version=3):
    """
    An onionpeer object as class_singleWorker.sendOnionPeerObj builds it:
    nonce(8) + expiresTime(8) + objectType(4), then version, stream, port
    and host. processonion() skips the first 20 bytes by construction.
    """
    body = encodeVarint(port) + protocol.encodeHost(host)
    return (
        b'\x00' * 8
        + struct.pack('>Q', 1)
        + struct.pack('>I', protocol.OBJECT_ONIONPEER)
        + encodeVarint(version) + encodeVarint(stream) + body)


@pytest.fixture(autouse=True)
def clean_knownnodes():
    """knownNodes is a plain dict keyed by stream, not a defaultdict."""
    saved = {s: dict(p) for s, p in knownnodes.knownNodes.items()}
    knownnodes.knownNodes.clear()
    knownnodes.knownNodes.update({s: {} for s in range(1, 4)})
    try:
        yield knownnodes.knownNodes
    finally:
        knownnodes.knownNodes.clear()
        knownnodes.knownNodes.update(saved)


def peers(stream=1):
    return [(p.host, p.port) for p in knownnodes.knownNodes[stream]]


# ---------------------------------------------------------------------------
# Golden: legitimate onionpeer objects must still be accepted, unchanged.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host,label", [
    (V3_ONION, 'v3 onion service'),
    (V2_ONION, 'v2 onion service'),
    ('8.8.8.8', 'IPv4-mapped host'),
])
def test_golden_valid_onionpeer_lands_unchanged(host, label):
    """The acceptance side. A bound too tight silently stops peer discovery."""
    objectProcessor.processonion(onionpeer_object(host, 8444))
    assert peers() == [(host, 8444)], label


@pytest.mark.parametrize("port", [1, 80, 8444, 8080, 65535])
def test_golden_every_legal_port_is_accepted(port):
    """The whole legal range, including both edges."""
    objectProcessor.processonion(onionpeer_object('8.8.8.8', port))
    assert peers() == [('8.8.8.8', port)]


def test_golden_valid_object_reaches_the_right_stream():
    objectProcessor.processonion(onionpeer_object(V3_ONION, 8444, stream=2))
    assert peers(2) == [(V3_ONION, 8444)]
    assert peers(1) == []


# ---------------------------------------------------------------------------
# Hostile: an out-of-range port must never enter knownNodes.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("port,label", [
    (2 ** 64 - 1, 'the varint maximum'),
    (65536, 'one past the top of the range'),
    (0, 'port zero -- not connectable, and not a real peer'),
    (2 ** 16, 'the 16-bit boundary'),
    (2 ** 32, 'a value that truncates to 0 in 16 bits'),
])
def test_hostile_port_is_rejected(port, label):
    objectProcessor.processonion(onionpeer_object('8.8.8.8', port))
    assert peers() == [], label


def test_hostile_port_on_an_onion_host_is_rejected_too():
    """
    The IPv4-mapped host is not required: connect_ex checks the port range
    before it resolves the name, so an .onion peer poisons just as well.
    """
    objectProcessor.processonion(onionpeer_object(V3_ONION, 2 ** 64 - 1))
    assert peers() == []


def test_rejection_does_not_disturb_peers_already_known():
    objectProcessor.processonion(onionpeer_object(V3_ONION, 8444))
    objectProcessor.processonion(onionpeer_object('8.8.8.8', 2 ** 64 - 1))
    assert peers() == [(V3_ONION, 8444)]


# ---------------------------------------------------------------------------
# Persistence: an already-poisoned cache must heal, not reload the poison.
# ---------------------------------------------------------------------------

def test_poisoned_knownnodes_dat_is_dropped_on_load():
    """
    The port survived a restart because json_deserialize_knownnodes did no
    validation. Anyone poisoned before this fix must recover by restarting,
    not be stuck until the 28-day age-out.
    """
    poisoned = io.StringIO(
        '[{"stream": 1,'
        ' "peer": {"host": "8.8.8.8", "port": 18446744073709551615},'
        ' "info": {"lastseen": 1626611891, "rating": 0, "self": false}},'
        ' {"stream": 1,'
        ' "peer": {"host": "1.2.3.4", "port": 8444},'
        ' "info": {"lastseen": 1626611891, "rating": 0, "self": false}}]')

    knownnodes.json_deserialize_knownnodes(poisoned)

    assert peers() == [('1.2.3.4', 8444)], 'the good peer must survive'


def test_knownnodes_dat_with_a_non_integer_port_is_dropped():
    """
    JSON carries no type discipline: the file is attacker-influenced through
    exactly the path above, so a string or null where an int belongs must
    not become a Peer that later explodes in struct.pack.
    """
    for value in ('"8444"', 'null', '"not-a-port"', '-1', '3.5'):
        knownnodes.knownNodes[1].clear()
        source = io.StringIO(
            '[{"stream": 1, "peer": {"host": "8.8.8.8", "port": %s},'
            ' "info": {"lastseen": 1626611891}}]' % value)
        knownnodes.json_deserialize_knownnodes(source)
        assert peers() == [], 'port %s was accepted' % value


def test_golden_knownnodes_dat_roundtrip_is_unchanged():
    """Characterisation: valid nodes must serialise and reload identically."""
    knownnodes.addKnownNode(1, Peer(V3_ONION, 8444), lastseen=1626611891)
    knownnodes.addKnownNode(1, Peer('1.2.3.4', 8080), lastseen=1626611892)
    before = {p: dict(i) for p, i in knownnodes.knownNodes[1].items()}

    buf = io.StringIO()
    knownnodes.json_serialize_knownnodes(buf)
    buf.seek(0)
    knownnodes.knownNodes[1].clear()
    knownnodes.json_deserialize_knownnodes(buf)

    assert knownnodes.knownNodes[1] == before


# ---------------------------------------------------------------------------
# Containment: no malformed peer may ever be fatal to the network thread.
# ---------------------------------------------------------------------------

def test_overflow_error_is_not_an_oserror():
    """
    The reason this bug exists, pinned so nobody 'simplifies' the except
    clause back. `except socket.error` is `except OSError`, and neither
    OverflowError nor struct.error is one.
    """
    with pytest.raises(OverflowError) as exc:
        import socket
        sock = socket.socket()
        try:
            sock.connect_ex(('8.8.8.8', 2 ** 64 - 1))
        finally:
            sock.close()
    assert not isinstance(exc.value, OSError)

    with pytest.raises(struct.error) as exc:
        struct.pack('>H', 2 ** 64 - 1)
    assert not isinstance(exc.value, OSError)


@pytest.mark.parametrize("raised", [
    OverflowError('port must be 0-65535'),
    ValueError('bad port'),
    struct.error('ushort format requires 0 <= number <= 65535'),
])
def test_connectionpool_loop_survives_a_malformed_peer(raised, monkeypatch):
    """
    Even with the two guards above, a poisoned peer could still arrive from
    a knownnodes.dat written by an older build, or from a path nobody has
    thought of yet. Constructing a connection must never be able to take
    the Asyncore thread down with it.
    """
    import threading

    from bmconfigparser import config
    from network import connectionpool, tcp

    # loop() only reaches the connect block when it is actually spawning
    # outbound connections. Without these it returns early and the test
    # would prove nothing -- which is what the `attempts` assertion below
    # is there to catch.
    for option, value in (
            ('dontconnect', 'false'),
            ('sendoutgoingconnections', 'true'),
            ('socksproxytype', 'none'),
            ('maxoutboundconnections', '8'),
    ):
        monkeypatch.setitem(
            config._sections['bitmessagesettings'], option, value)
    monkeypatch.setattr(
        state, 'maximumNumberOfHalfOpenConnections', 4, raising=False)
    # Skip startBootstrappers(). It runs before the block under test and
    # calls tcp.bootstrap(connection_class), which does
    # `class Bootstrapper(connection_class)` -- so the stub below would blow
    # up there with a TypeError, never reaching the connect block. Left
    # implicit, this test passed only because an earlier test in the file
    # had set knownNodesActual as a side effect, and failed the moment it
    # was run in isolation with -k.
    monkeypatch.setattr(knownnodes, 'knownNodesActual', True)

    pool = connectionpool.BMConnectionPool()
    monkeypatch.setattr(pool, '_bootstrapped', True, raising=False)
    attempts = []

    def explode(peer):
        attempts.append(peer)
        raise raised

    # loop() imports these from .tcp locally, so patch them at the source.
    monkeypatch.setattr(tcp, 'TCPConnection', explode)
    monkeypatch.setattr(tcp, 'Socks5BMConnection', explode)
    monkeypatch.setattr(tcp, 'Socks4aBMConnection', explode)
    monkeypatch.setattr(
        pool, 'trustedPeer', Peer('8.8.8.8', 2 ** 64 - 1), raising=False)
    monkeypatch.setattr(state, 'streams', [1], raising=False)
    # loop() finishes in asyncore.loop, which reads current_thread().stop --
    # BMNetworkThread is a StoppableThread and has one; the test runner's
    # main thread does not. Supply it, or the test dies past the code under
    # test and proves nothing about it.
    main = threading.current_thread()
    monkeypatch.setattr(main, 'stop', threading.Event(), raising=False)

    # Must not propagate: BMNetworkThread.run re-raises whatever escapes
    # loop(), which permanently ends the Asyncore thread.
    pool.loop()

    assert attempts, (
        'the poisoned peer was never dialled, so this test would pass even '
        'with no containment at all')
