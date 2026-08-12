"""
Onion address handling on the wire, v2 vs v3.

Tor removed v2 onion services in 2021, so every onion node today has a
56-character v3 address. Bitmessage's wire encoding for hosts is the
16-byte OnionCat-style form (a 6-byte prefix plus the 10 bytes of a v2
address), and a v3 address does not fit: ``encodeHost`` produces **41**
bytes for it.

Two paths carry an onion host, and they behave differently:

* **onionpeer objects** (``OBJECT_ONIONPEER``, assembled in
  ``class_singleWorker.sendOnionPeerObj`` and parsed by
  ``objectProcessor.processonion``) put the encoded host at the end of the
  payload, and ``checkIPAddress`` base32-encodes *everything* after the
  prefix — so v3 survives the round trip intact. This is how a v3 node is
  reachable at all.
* **addr messages** use a fixed ``16s`` host field
  (``bmproto._decode_addr`` → ``"LQIQ16sH"``). Splicing a 41-byte host in
  there would desynchronize every following entry in the payload.
  ``tcp.sendAddr`` is what keeps that from happening: it filters
  ``.onion`` peers out of the advertisement entirely.

That filter is therefore load-bearing, not an optimization — these tests
pin it, and the v3 round trip, so neither can be "cleaned up" without the
failure being obvious.
"""

import base64

import pytest

import protocol

# a real v3 service id (56 chars) and a historical v2 one (16 chars)
V3_ONION = 't33a5rcgcv4cvoopvqhf6nwcyrfcghqb7wrexef3noncntcgyqrpgwqd.onion'
V2_ONION = 'quzwelsuziwqgpt2.onion'
ONION_PREFIX = b'\xfd\x87\xd8\x7e\xeb\x43'


def test_v2_onion_encodes_to_the_16_byte_wire_form():
    encoded = protocol.encodeHost(V2_ONION)
    assert len(encoded) == 16
    assert encoded.startswith(ONION_PREFIX)


def test_v3_onion_does_not_fit_the_16_byte_wire_form():
    """The reason .onion peers must stay out of addr messages"""
    encoded = protocol.encodeHost(V3_ONION)
    assert encoded.startswith(ONION_PREFIX)
    assert len(encoded) == 41          # 6 prefix + 35 address bytes
    assert len(encoded) != 16


@pytest.mark.parametrize('onion', [V2_ONION, V3_ONION])
def test_onion_roundtrips_through_check_ip_address(onion):
    """encodeHost -> checkIPAddress is how onionpeer objects travel"""
    recovered = protocol.checkIPAddress(protocol.encodeHost(onion))
    assert recovered == onion


def test_v3_roundtrip_uses_the_full_remainder():
    """checkIPAddress must not truncate to 10 address bytes.

    If it ever slices a fixed width, v3 peers silently turn into bogus
    16-character addresses that nothing can connect to.
    """
    encoded = protocol.encodeHost(V3_ONION)
    recovered = protocol.checkIPAddress(encoded)
    assert len(recovered) == len(V3_ONION)
    assert base64.b32decode(
        recovered.split('.')[0].upper()) == encoded[len(ONION_PREFIX):]


def test_onion_networktype():
    assert protocol.networkType(V3_ONION) == 'onion'
    assert protocol.networkType('127.0.0.1') == 'IPv4'
    assert protocol.networkType('::1') == 'IPv6'


def test_onion_hosts_are_excluded_from_addr_advertisements():
    """tcp.sendAddr's `.onion` filter keeps addr messages parseable.

    Guard test: the addr entry format has a fixed 16-byte host field, so
    advertising a v3 onion would corrupt the whole payload for every
    receiving peer.
    """
    import inspect

    from network import tcp
    source = inspect.getsource(tcp.TCPConnection.sendAddr)
    assert ".endswith('.onion')" in source or '.endswith(".onion")' in source


def test_addr_entry_host_field_is_fixed_width():
    """Pins the assumption the filter above protects."""
    import inspect

    from network import bmproto
    source = inspect.getsource(bmproto.BMProto._decode_addr)
    assert '16s' in source


def test_assemble_addr_message_with_ipv4_is_well_formed():
    """Sanity: a normal addr entry is 38 bytes of body per peer."""
    from network.node import Peer

    payload = protocol.assembleAddrMessage(
        [(1, Peer('127.0.0.1', 8444), 1600000000)])
    # header(24) + varint count(1) + 8 time + 4 stream + 8 services
    # + 16 host + 2 port
    assert len(payload) == 24 + 1 + 8 + 4 + 8 + 16 + 2


# --------------------------------------------------------------------------- #
# Hostile input (onionpeer objects carry a variable-length host field)         #
# --------------------------------------------------------------------------- #
def test_short_ipv4_mapped_host_is_rejected_not_raised():
    """objectProcessor.processonion hands over an arbitrary-length slice.

    Twelve bytes of IPv4-mapped prefix and nothing after used to reach
    ``inet_ntop`` and raise ValueError, which surfaced as 'Critical error
    within objectProcessorThread' for anyone who cared to send it.
    """
    assert protocol.checkIPAddress(
        b'\x00' * 10 + b'\xff\xff') is False


@pytest.mark.parametrize('body_len', [0, 1, 9, 11, 16, 34, 36, 64])
def test_onion_hosts_of_the_wrong_width_are_rejected(body_len):
    """Only v2 (10 bytes) and v3 (35 bytes) service ids are addresses.

    Every other length base32-encodes to a '='-padded string that is not
    a hostname; those were being stored in knownnodes as junk peers.
    """
    host = ONION_PREFIX + b'\x11' * body_len
    result = protocol.checkIPAddress(host)
    assert result is False, 'accepted %r' % (result,)


@pytest.mark.parametrize('body_len', [10, 35])
def test_onion_hosts_of_valid_width_are_accepted(body_len):
    host = ONION_PREFIX + b'\x11' * body_len
    result = protocol.checkIPAddress(host)
    assert isinstance(result, str) and result.endswith('.onion')
    assert '=' not in result


def test_no_padded_onion_names_survive_any_length():
    """Property check across the whole plausible range"""
    for body_len in range(0, 64):
        result = protocol.checkIPAddress(ONION_PREFIX + b'\x11' * body_len)
        if result:
            assert '=' not in result
