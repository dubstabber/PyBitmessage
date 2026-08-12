"""
Regression tests for the Phase 2 SOCKS / UPnP / knownnodes fixes.

These cover the Tor/proxy hostname byte encoding (all .onion connectivity
broke on str+bytes concatenation), the UPnP SSDP response parser (bytes
from recvfrom split with a str separator), and two knownnodes bugs: the
local-file pickle RCE gadget (removed) and trimKnownNodes indexing a Peer
namedtuple with a string.
"""
import struct

import pytest

pytestmark = pytest.mark.network


# --------------------------------------------------------------------------- #
# SOCKS5 remote-DNS connect builds a bytes request                            #
# --------------------------------------------------------------------------- #
def test_socks5_remote_dns_request_is_bytes():
    from network.node import Peer
    from network.proxy import Proxy
    from network.socks5 import Socks5Connection

    Proxy._auth = None
    conn = Socks5Connection.__new__(Socks5Connection)
    conn.destination = Peer("example.onion", 8444)
    conn._remote_dns = True

    written = []
    conn.append_write_buf = written.append
    conn.set_state = lambda *a, **k: None

    conn.state_auth_done()

    blob = b"".join(written)
    assert isinstance(blob, bytes)
    # addr-type 0x03 (domain), length, the host bytes, then the >H port
    assert b"\x03" in blob
    assert b"example.onion" in blob
    assert blob.endswith(struct.pack(">H", 8444))


def test_socks5_username_password_auth_is_bytes():
    from network.node import Peer
    from network.proxy import Proxy
    from network.socks5 import Socks5

    Proxy._auth = ("user", "s3cr3t")
    try:
        conn = Socks5.__new__(Socks5)
        conn.read_buf = struct.pack("BB", 5, 2)  # server selects user/pass
        written = []
        conn.append_write_buf = written.append
        conn.set_state = lambda *a, **k: None

        conn.state_auth_1()

        blob = b"".join(written)
        assert isinstance(blob, bytes)
        assert b"user" in blob and b"s3cr3t" in blob
    finally:
        Proxy._auth = None


# --------------------------------------------------------------------------- #
# UPnP SSDP response parses from bytes                                        #
# --------------------------------------------------------------------------- #
def test_upnp_router_parses_bytes_ssdp_response():
    import upnp

    response = (
        b"HTTP/1.1 200 OK\r\n"
        b"CACHE-CONTROL: max-age=1800\r\n"
        b"LOCATION: http://192.168.1.1:5000/rootDesc.xml\r\n"
        b"ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n"
        b"\r\n"
    )
    # The Router constructor fetches the LOCATION URL; stop after header
    # parsing by pointing it at a scheme it refuses.
    bad = response.replace(
        b"http://192.168.1.1", b"ftp://192.168.1.1")
    with pytest.raises(upnp.UPnPError):
        upnp.Router(bad, "192.168.1.1")


# --------------------------------------------------------------------------- #
# knownnodes: pickle gadget removed, trim fixed                              #
# --------------------------------------------------------------------------- #
def test_knownnodes_has_no_pickle_gadget():
    import inspect

    import network.knownnodes as kn

    source = inspect.getsource(kn)
    assert "import pickle" not in source
    assert "pickle.load" not in source
    assert not hasattr(kn, "pickle_deserialize_old_knownnodes")
    assert not hasattr(kn, "pickle")


def test_trim_known_nodes_sorts_by_value_lastseen(monkeypatch):
    import network.knownnodes as kn
    from network.node import Peer

    monkeypatch.setattr(
        kn.config, "safeGetInt",
        lambda section, option, default=0: 3 if option == "maxnodes" else default)
    monkeypatch.setattr(kn, "knownNodesTrimAmount", 2)

    stream = {
        Peer("10.0.0.%i" % i, 8444): {"lastseen": 1000 + i, "rating": 0.0}
        for i in range(5)
    }
    monkeypatch.setattr(kn, "knownNodes", {1: stream})

    # Must not raise (the old key=lambda x: x['lastseen'] TypeError'd on the
    # Peer namedtuple) and must drop the two oldest by lastseen.
    kn.trimKnownNodes(1)

    remaining = kn.knownNodes[1]
    assert len(remaining) == 3
    assert Peer("10.0.0.0", 8444) not in remaining  # lastseen 1000, oldest
    assert Peer("10.0.0.1", 8444) not in remaining  # lastseen 1001
    assert Peer("10.0.0.4", 8444) in remaining       # newest survives
