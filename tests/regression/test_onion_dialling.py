"""
An ``.onion`` peer must actually be dialled.

Reported from a running node: Tor running, ``socksproxytype = SOCKS5``,
18 ``.onion`` peers in ``knownnodes.dat`` -- and not one onion connection
ever appeared in Network Status. No errors, no warnings, nothing in the
log. Six of those eight peers tested were reachable through the same Tor
instance with a hand-rolled SOCKS5 handshake, so the network was fine.

The dial site is::

    if chosen.host.endswith(".onion") and Proxy.onion_proxy:
        if onionsocksproxytype == "SOCKS5":
            self.addConnection(Socks5BMConnection(chosen))
        elif onionsocksproxytype == "SOCKS4a":
            self.addConnection(Socks4aBMConnection(chosen))
    elif socksproxytype == "SOCKS5":
        ...

``onion_proxy`` is an **instance** property (it returns
``self.__class__._onion_proxy``), so ``Proxy.onion_proxy`` -- read on the
class, as here -- evaluates to the ``property`` object itself, which is
**always truthy**. Every onion peer therefore entered the outer branch.
``onionsocksproxytype`` is absent from ``default.ini`` and defaults to
``''``, so neither inner branch matched, and the peer was dropped on the
floor: no connection, no log line, no error. The peer had already been
selected and paid for by ``chooseConnection``.

That is the same defect Phase 4.5 fixed on the *assignment* side --
"``Proxy.proxy``/``onion_proxy`` assigned on the class, which replaced the
property descriptor so validation never ran" (PLAN.md) -- left in place on
the *read* side.

Pre-existing, not a port regression: byte-identical at ``d21abde``.
"""
import threading

import pytest

import state
from network.node import Peer

pytestmark = pytest.mark.network

ONION = Peer(
    '7fz2x5bzm2esntfazyvec3t2kulembs2kdr4zhkmg7x6ykyspgfx4oyd.onion', 8444)
CLEARNET = Peer('8.8.8.8', 8444)


@pytest.fixture
def dial_recorder(monkeypatch):
    """Drive connectionpool.loop() and record which connection class it picks."""
    from bmconfigparser import config
    from network import connectionpool, knownnodes, tcp
    from network.proxy import Proxy

    attempts = []

    def recorder(name):
        def make(peer):
            attempts.append((name, peer))
            raise RuntimeError('stop before a real socket')
        return make

    monkeypatch.setattr(tcp, 'Socks5BMConnection', recorder('socks5'))
    monkeypatch.setattr(tcp, 'Socks4aBMConnection', recorder('socks4a'))
    monkeypatch.setattr(tcp, 'TCPConnection', recorder('tcp'))
    monkeypatch.setattr(knownnodes, 'knownNodesActual', True)
    monkeypatch.setattr(state, 'streams', [1], raising=False)
    monkeypatch.setattr(
        state, 'maximumNumberOfHalfOpenConnections', 4, raising=False)
    monkeypatch.setattr(
        threading.current_thread(), 'stop', threading.Event(), raising=False)
    saved_onion = Proxy._onion_proxy
    monkeypatch.setattr(Proxy, '_onion_proxy', saved_onion, raising=False)

    def run(peer, **settings):
        for option, value in dict(
                {'dontconnect': 'false', 'sendoutgoingconnections': 'true',
                 'maxoutboundconnections': '8'}, **settings).items():
            monkeypatch.setitem(
                config._sections['bitmessagesettings'], option, value)
        pool = connectionpool.BMConnectionPool()
        monkeypatch.setattr(pool, '_bootstrapped', True, raising=False)
        monkeypatch.setattr(pool, 'trustedPeer', peer, raising=False)
        attempts.clear()
        try:
            pool.loop()
        except RuntimeError:
            # the recorder raises to stop before a real socket is opened;
            # connectionpool.loop deliberately does not catch RuntimeError
            pass
        return list(attempts)

    return run


def test_an_onion_peer_is_dialled_through_the_plain_socks_proxy(dial_recorder):
    """
    The reported configuration: Tor on 9050, no separate onion proxy.

    Tor resolves and routes .onion natively over SOCKS5, so this is the
    normal way to reach onion peers and it must produce a dial.
    """
    attempts = dial_recorder(
        ONION, socksproxytype='SOCKS5', onionsocksproxytype='')

    assert attempts, (
        'the onion peer was selected and then silently dropped -- no '
        'connection attempted and nothing logged')
    assert attempts[0][0] == 'socks5'
    assert attempts[0][1] == ONION


def test_an_onion_peer_is_dialled_through_a_dedicated_onion_proxy(
        dial_recorder, monkeypatch):
    """The configured-onion-proxy path must keep working."""
    from network.proxy import Proxy

    monkeypatch.setattr(Proxy, '_onion_proxy', ('127.0.0.1', 9050))
    attempts = dial_recorder(
        ONION, socksproxytype='SOCKS5', onionsocksproxytype='SOCKS5')

    assert attempts and attempts[0][0] == 'socks5'


def test_a_clearnet_peer_still_uses_the_plain_proxy(dial_recorder):
    """Characterisation: the non-onion path is untouched."""
    attempts = dial_recorder(
        CLEARNET, socksproxytype='SOCKS5', onionsocksproxytype='')
    assert attempts and attempts[0][0] == 'socks5'


def test_a_clearnet_peer_without_a_proxy_uses_tcp(dial_recorder):
    """Characterisation: no proxy at all."""
    attempts = dial_recorder(
        CLEARNET, socksproxytype='none', onionsocksproxytype='')
    assert attempts and attempts[0][0] == 'tcp'


@pytest.mark.parametrize("socks,onion_socks", [
    ('SOCKS5', ''), ('SOCKS5', 'SOCKS5'), ('SOCKS5', 'SOCKS4a'),
    ('SOCKS4a', ''), ('SOCKS5', 'none'), ('SOCKS5', 'nonsense'),
])
def test_no_configuration_silently_drops_a_chosen_peer(
        dial_recorder, socks, onion_socks):
    """
    The general contract, which is what actually failed here. Choosing a
    peer costs a pass through chooseConnection; dropping it afterwards
    without a connection *or* a log line is never right, whatever the
    proxy settings say.
    """
    attempts = dial_recorder(
        ONION, socksproxytype=socks, onionsocksproxytype=onion_socks)
    assert attempts, (
        'socksproxytype=%r onionsocksproxytype=%r silently dropped the peer'
        % (socks, onion_socks))
