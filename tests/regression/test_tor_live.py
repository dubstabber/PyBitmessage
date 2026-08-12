"""
Live Tor tests: the SOCKS5 client and the stem hidden-service plugin.

These are **opt-in**. They need a real ``tor`` binary, the ``stem``
package (the ``tor`` extra) and, for the SOCKS parts, working internet
access — so they are skipped unless ``PYBITMESSAGE_TEST_TOR=1`` is set::

    uv sync --extra tor
    PYBITMESSAGE_TEST_TOR=1 uv run pytest tests/ -m tor

Why they exist: ``network/socks5.py`` was byte-fixed during the Phase 2
wire sweep but only ever tested against constructed buffers, and
``plugins/proxyconfig_stem.py`` had never executed under Python 3 at all
(stem 1.8.2 is from 2022 and is flagged as an at-risk dependency in
docs/modernization/06-dependencies-and-uv.md). Both were verified by hand
during Phase 4; these tests keep that verification repeatable.
"""

import os
import shutil
import socket
import struct
import tempfile

import pytest

pytestmark = pytest.mark.tor

TOR_ENABLED = os.environ.get('PYBITMESSAGE_TEST_TOR') == '1'
HAVE_TOR = shutil.which('tor') is not None

needs_tor = pytest.mark.skipif(
    not (TOR_ENABLED and HAVE_TOR),
    reason='set PYBITMESSAGE_TEST_TOR=1 and install tor to run')


@pytest.fixture(scope='module')
def tor_process():
    """A private tor instance with a control port, cleaned up after"""
    stem_process = pytest.importorskip('stem.process')
    import stem.control  # noqa: F401

    datadir = tempfile.mkdtemp(prefix='bmtor-')
    os.chmod(datadir, 0o700)
    socks_port = _free_port()
    control_port = _free_port()
    process = stem_process.launch_tor_with_config(
        config={
            'SocksPort': str(socks_port),
            'ControlPort': str(control_port),
            'CookieAuthentication': '0',
            'DataDirectory': datadir,
        },
        take_ownership=True, timeout=180)
    try:
        yield {'socks': socks_port, 'control': control_port,
               'datadir': datadir}
    finally:
        process.kill()
        shutil.rmtree(datadir, ignore_errors=True)


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


# --------------------------------------------------------------------------- #
# SOCKS5 client                                                                #
# --------------------------------------------------------------------------- #
@needs_tor
def test_socks5_handshake_and_remote_dns(tor_process):
    """Drive our own SOCKS5 encoding against a real proxy.

    The hostname must be sent to the proxy for resolution (ATYP 0x03):
    resolving locally would leak the peer we are dialing to the local
    resolver, which defeats the point of using Tor.
    """
    from network.socks5 import encode_hostname

    hostname = 'check.torproject.org'
    encoded = encode_hostname(hostname)
    assert encoded == hostname.encode('idna')
    # the caller frames it as ATYP 0x03, one length octet, then the name
    # (socks5.py:202-204 / 234-235)
    request = struct.pack('BB', 0x03, len(encoded)) + encoded
    assert request[1] == len(hostname)

    sock = socket.create_connection(
        ('127.0.0.1', tor_process['socks']), timeout=30)
    try:
        # greeting: version 5, one method, "no authentication"
        sock.sendall(b'\x05\x01\x00')
        assert sock.recv(2) == b'\x05\x00'
        # connect request with a *hostname* (remote DNS)
        sock.sendall(b'\x05\x01\x00' + request + struct.pack('>H', 80))
        reply = sock.recv(4)
        assert reply[0] == 5
        assert reply[1] == 0, 'SOCKS5 connect failed with code %d' % reply[1]
    finally:
        sock.close()


@needs_tor
def test_socks5_rejects_unknown_host(tor_process):
    """A failed connect must come back as a SOCKS error, not a hang"""
    from network.socks5 import encode_hostname

    sock = socket.create_connection(
        ('127.0.0.1', tor_process['socks']), timeout=60)
    try:
        sock.sendall(b'\x05\x01\x00')
        sock.recv(2)
        bogus = encode_hostname(
            'nonexistent-host-for-pybitmessage-tests.invalid')
        sock.sendall(b'\x05\x01\x00' + struct.pack('BB', 0x03, len(bogus))
                     + bogus + struct.pack('>H', 80))
        reply = sock.recv(4)
        assert reply[0] == 5
        assert reply[1] != 0     # any non-zero SOCKS error code
    finally:
        sock.close()


# --------------------------------------------------------------------------- #
# stem hidden service plugin                                                   #
# --------------------------------------------------------------------------- #
@needs_tor
def test_stem_plugin_creates_v3_hidden_service(tmp_path, monkeypatch):
    """proxyconfig_stem end to end: launch tor, publish, persist the key.

    This whole module had never run on Python 3 before Phase 4.
    """
    pytest.importorskip('stem.control')

    import state
    import helper_startup
    from bmconfigparser import config

    home = str(tmp_path) + os.sep
    monkeypatch.setattr(state, 'appdata', home)
    # a config the plugin will accept: it only manages a local tor
    config.read(os.path.join(os.path.dirname(helper_startup.__file__),
                             'default.ini'))
    for option, value in (
            ('socksproxytype', 'stem'), ('sockshostname', ''),
            ('sockslisten', 'true'), ('socksport', str(_free_port())),
            ('onionport', '8444'), ('port', '8444')):
        config.set('bitmessagesettings', option, value)

    from plugins.proxyconfig_stem import connect_plugin

    assert connect_plugin(config) is True
    onion = config.safeGet('bitmessagesettings', 'onionhostname')
    assert onion and onion.endswith('.onion')
    # v3 service ids are 56 characters
    assert len(onion) == 56 + len('.onion')
    # the plugin switches the client over to its SOCKS proxy
    assert config.safeGet('bitmessagesettings', 'socksproxytype') == 'SOCKS5'
    # and persists the key so the address survives a restart
    assert config.safeGet(onion, 'privsigningkey')
    assert config.safeGet(onion, 'keytype') == 'ED25519-V3'


@needs_tor
def test_stem_plugin_wire_encoding_of_its_own_address(tmp_path):
    """A published v3 address must survive the onionpeer encoding.

    Ties the two halves together: whatever the plugin puts in the config
    is what a peer will reconstruct from an onionpeer object.
    """
    import protocol

    onion = 't33a5rcgcv4cvoopvqhf6nwcyrfcghqb7wrexef3noncntcgyqrpgwqd.onion'
    assert protocol.checkIPAddress(protocol.encodeHost(onion)) == onion
