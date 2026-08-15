"""
Phase 6.1 -- ``BMProto.decode_payload_content`` must bound the array and
length counts it reads off the wire.

Two halves, and the order matters.

**The golden half comes first and is the non-negotiable one.** This decoder
is the *acceptance* path for every message the network sends us. A bound
that is even slightly too tight does not crash -- it silently stops
accepting legitimate ``addr``/``inv`` traffic, and a node that stops
accepting those stops syncing without ever logging an error. That is the
silent divergence this project rates above a crash, so every legal frame
below was decoded with the pre-fix code and frozen here verbatim; the fix
must reproduce them exactly.

**The hostile half** pins the defect. ``decode_payload_content`` read an
array count straight out of a varint -- a value the peer chooses freely in
``0 .. 2**64-1`` -- and looped that many times. The fixed-width tokens
(``H``/``I``/``Q``) raise ``struct.error`` on an exhausted buffer and are
caught, but ``v`` and ``s`` never raise: ``decodeVarint`` on an empty slice
returns ``(0, 0)`` and a slice past the end returns ``b''``. So the loop
just counted down, appending.

Measured on the pre-fix code (700 MB RLIMIT_AS, 6 s budget):

===========================  ==========================================
frame                        pre-fix behaviour
===========================  ==========================================
``version`` streams=2**64-1  never returns, RSS 50 -> 123 MB, climbing
``inv`` count=2**64-1        never returns, payloadOffset past 44 M
``error`` banlen=2**64-1     returns, but payloadOffset is 1.8e19
``addr`` count=2**64-1       raises struct.error (subpattern starts ``Q``)
===========================  ==========================================

The ``version`` row is the one that matters: ``state_bm_command`` allows
``error``, ``version`` and ``verack`` when ``not self.fullyEstablished``,
so a **93-byte packet from an unauthenticated stranger**, with no
proof-of-work and no completed handshake, permanently consumes one of the
three default ``ReceiveQueueThread`` workers. Three of them starve all
network processing while RSS climbs to the OOM killer, and the node stays
alive and listening throughout, so a supervisor sees nothing wrong.

The ``error`` and ``addr`` rows are recorded because the Phase 6 plan
listed them as vulnerable and direct measurement says they are not -- they
terminate. They are still pinned here: ``error`` because returning a
parse whose ``payloadOffset`` overran by 1.8e19 is its own bug (the guard
that was meant to catch it, at the end of the function, is unreachable dead
code -- the ``while True`` has exactly one exit, the ``return`` at depth 0),
and ``addr`` because it must keep terminating.
"""
import struct
import threading
import time

import pytest

from addresses import encodeVarint
from network.bmproto import BMProto, BMProtoInsufficientDataError

pytestmark = pytest.mark.network


def decode(payload, pattern, payload_length=None):
    """Drive the decoder in isolation, as network/tests already do."""
    conn = BMProto.__new__(BMProto)
    conn.payload = payload
    conn.payloadOffset = 0
    # state_bm_header sets this from the frame header and caps it at
    # MAX_MESSAGE_SIZE; decode_payload_content trusts it, not len(payload).
    conn.payloadLength = len(payload) if payload_length is None else payload_length
    return conn.decode_payload_content(pattern), conn.payloadOffset


def ipv4(addr):
    """The 16-byte IPv4-mapped host field used by addr/version."""
    return b'\x00' * 10 + b'\xff\xff' + bytes(map(int, addr.split('.')))


def addr_item(when, stream, services, ip, port):
    return (
        struct.pack('>QIQ', when, stream, services) + ipv4(ip)
        + struct.pack('>H', port))


# ---------------------------------------------------------------------------
# Golden frames: legal traffic, decoded by the pre-fix code and frozen.
# ---------------------------------------------------------------------------

GOLDEN_ADDR = (
    encodeVarint(3)
    + addr_item(1626611891, 1, 1, '127.0.0.1', 8444)
    + addr_item(1626611892, 1, 1, '8.8.8.8', 8080)
    + addr_item(1626611893, 2, 3, '1.2.3.4', 18444))

GOLDEN_ADDR_DECODED = [
    [1626611891, 1, 1, ipv4('127.0.0.1'), 8444],
    [1626611892, 1, 1, ipv4('8.8.8.8'), 8080],
    [1626611893, 2, 3, ipv4('1.2.3.4'), 18444],
]

GOLDEN_NODE = struct.pack('>Q', 1) + ipv4('127.0.0.1') + struct.pack('>H', 8444)

GOLDEN_USER_AGENT = b'/PyBitmessage:0.6.3.2/'

GOLDEN_VERSION = (
    struct.pack('>IQQ', 3, 1, 1626611891)
    + GOLDEN_NODE + GOLDEN_NODE
    + struct.pack('>Q', 0x1122334455667788)
    + encodeVarint(len(GOLDEN_USER_AGENT)) + GOLDEN_USER_AGENT
    + encodeVarint(2) + encodeVarint(1) + encodeVarint(2))

GOLDEN_ERROR_TEXT = b'unknown command'
GOLDEN_ERROR = (
    encodeVarint(1) + encodeVarint(0)
    + encodeVarint(0)
    + encodeVarint(len(GOLDEN_ERROR_TEXT)) + GOLDEN_ERROR_TEXT)


def test_golden_addr_decode_is_unchanged():
    """A 3-peer addr must decode to exactly the frozen structure."""
    decoded, offset = decode(GOLDEN_ADDR, "LQIQ16sH")
    assert decoded == GOLDEN_ADDR_DECODED
    assert offset == len(GOLDEN_ADDR) == 115


def test_golden_max_legal_addr_decode_is_unchanged():
    """
    MAX_ADDR_COUNT peers is the largest addr a conforming peer sends, and
    it is exactly the frame a too-tight bound would start rejecting.
    """
    import protocol
    payload = encodeVarint(protocol.MAX_ADDR_COUNT) + b''.join(
        addr_item(1626611891 + n, 1, 1, '127.0.0.1', 8444)
        for n in range(protocol.MAX_ADDR_COUNT))
    decoded, offset = decode(payload, "LQIQ16sH")
    assert len(decoded) == protocol.MAX_ADDR_COUNT == 1000
    assert decoded[0] == [1626611891, 1, 1, ipv4('127.0.0.1'), 8444]
    assert decoded[-1] == [1626612890, 1, 1, ipv4('127.0.0.1'), 8444]
    assert offset == len(payload)


def test_golden_inv_decode_is_unchanged():
    """inv/getdata: a varint count of 32-byte inventory vectors."""
    hashes = [bytes(range(n, n + 32)) for n in (0, 32, 64)]
    payload = encodeVarint(3) + b''.join(hashes)
    decoded, offset = decode(payload, "l32s")
    assert decoded == hashes
    assert offset == len(payload) == 97


def test_golden_large_legal_inv_decode_is_unchanged():
    """
    A 50000-vector inv is legal right up to MAX_OBJECT_COUNT, which
    _command_inv checks *after* this decoder returns. 1.6 MB of payload,
    just under MAX_MESSAGE_SIZE -- the largest thing the bound must pass.
    """
    import protocol
    count = protocol.MAX_OBJECT_COUNT
    hashes = [bytes([n & 0xFF]) * 32 for n in range(count)]
    payload = encodeVarint(count) + b''.join(hashes)
    assert len(payload) <= protocol.MAX_MESSAGE_SIZE
    decoded, offset = decode(payload, "l32s")
    assert len(decoded) == count == 50000
    assert decoded[0] == b'\x00' * 32
    assert decoded[-1] == bytes([(count - 1) & 0xFF]) * 32
    assert offset == len(payload)


def test_golden_version_decode_is_unchanged():
    """
    The multi-stream version frame, including the trailing `lv` array of
    stream varints -- the exact token pair that was unbounded.
    """
    from network.node import Node
    decoded, offset = decode(GOLDEN_VERSION, "IQQiiQlslv")
    assert decoded == [
        3, 1, 1626611891,
        Node(services=1, host='127.0.0.1', port=8444),
        Node(services=1, host='127.0.0.1', port=8444),
        0x1122334455667788, GOLDEN_USER_AGENT,
        1, 2,
    ]
    assert offset == len(GOLDEN_VERSION) == 106


def test_golden_error_decode_is_unchanged():
    decoded, offset = decode(GOLDEN_ERROR, "vvlsls")
    assert decoded == [1, 0, b'', GOLDEN_ERROR_TEXT]
    assert offset == len(GOLDEN_ERROR) == 19


def test_golden_object_header_decode_is_unchanged():
    payload = (
        struct.pack('>QQI', 12345, 1712271487, 42)
        + encodeVarint(1) + encodeVarint(2))
    decoded, offset = decode(payload, "QQIvv")
    assert decoded == [12345, 1712271487, 42, 1, 2]
    assert offset == len(payload) == 22


def test_golden_node_decode_is_unchanged():
    decoded, offset = decode(GOLDEN_NODE, "Q16sH")
    assert decoded == [1, ipv4('127.0.0.1'), 8444]
    assert offset == len(GOLDEN_NODE) == 26


def test_golden_count_equal_to_remaining_bytes_is_accepted():
    """
    The bound is `>`, not `>=`: a frame whose declared length consumes
    exactly the rest of the payload is well-formed and must be accepted.
    This is the off-by-one that would silently break real traffic.

    Note the return shape: a bare `ls` yields the string wrapped in the
    depth-0 list, where the same token pair nested inside `vvlsls` yields it
    flat. That asymmetry is upstream behaviour, frozen here as-is.
    """
    text = b'exactly-the-rest'
    payload = encodeVarint(len(text)) + text
    decoded, offset = decode(payload, "ls")
    assert decoded == [text]
    assert offset == len(payload)

    # ...and the array form: 3 one-byte varints in the 3 remaining bytes.
    payload = encodeVarint(3) + b'\x01\x02\x03'
    assert decode(payload, "lv")[0] == [1, 2, 3]


def test_zero_count_arrays_keep_their_upstream_quirk():
    """
    A zero count does *not* produce an empty array: the stack machine
    pushes the subpattern frame with counter 0 and decrements only after
    processing, so it always parses exactly one element. Pre-fix:

        count=0 "lv"   -> [0]        (one varint off an empty buffer)
        count=0 "ls"   -> [b'']      (a zero-width slice)

    Both are unchanged by this commit -- neither advances payloadOffset
    past payloadLength, so neither trips the new per-token check. Frozen
    here so the quirk cannot drift silently; fixing it would be a wire
    *acceptance* change and belongs in its own commit with its own argument.
    """
    assert decode(encodeVarint(0), "lv")[0] == [0]
    assert decode(encodeVarint(0), "ls")[0] == [b'']


def test_zero_count_inv_now_rejects_instead_of_misparsing():
    """
    The one acceptance change in this commit, stated explicitly.

    An empty `inv`/`getdata` (payload `b'\\x00'`) used to parse as
    ``[b'']`` -- one zero-width slice whose 32-byte stride walked
    payloadOffset from 1 to 33, past a payloadLength of 1. It now raises
    BMProtoInsufficientDataError.

    This is safe, and the reason is worth stating rather than assuming:
    ``state_bm_command`` catches BMProtoInsufficientDataError, logs it at
    debug and leaves ``retval`` True, so the connection is **not** closed
    and the next frame is read normally. The pre-fix result was junk
    either way -- ``bm_command_getdata`` stored ``pendingUpload[b''] = now``
    and ``_command_inv`` iterated a zero-length inventory hash -- so nothing
    of value stopped being accepted.
    """
    with pytest.raises(BMProtoInsufficientDataError):
        decode(encodeVarint(0), "l32s")


def test_zero_count_addr_still_raises_struct_error_unchanged():
    """
    An empty `addr` raised ``struct.error`` from the leading Q of its
    subpattern before this commit and still does: ``decode_simple``
    advances payloadOffset and unpacks in one expression, so it raises
    from inside the token handler, before the new per-token check can run.

    Recorded because it is easy to assume the new check normalised this.
    It did not, and it does not need to -- ``state_bm_command`` catches
    ``struct.error`` too ('decoding error, skipping'), so the outcome for
    the connection is identical.
    """
    with pytest.raises(struct.error):
        decode(encodeVarint(0), "LQIQ16sH")


# ---------------------------------------------------------------------------
# Hostile frames: an unbounded count must be rejected, in bounded time.
# ---------------------------------------------------------------------------

def decode_within(payload, pattern, budget=5.0):
    """
    Run the decoder on a worker and report whether it returned at all.

    A plain call would hang the whole test session on the pre-fix code, and
    "the suite hangs" is a much worse signal than "the assertion failed".
    """
    result = {}

    def run():
        try:
            result['returned'] = decode(payload, pattern)
        except BaseException as exc:  # noqa: B036 - we want MemoryError too
            result['raised'] = exc

    worker = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(budget)
    return result, worker.is_alive(), time.monotonic() - started


HOSTILE_COUNT = 2 ** 64 - 1


def hostile_version(stream_count=HOSTILE_COUNT):
    """
    The pre-handshake frame. state_bm_command allows `version` when
    `not self.fullyEstablished`, and the only integrity gate is the SHA-512
    checksum, which the attacker computes over their own payload.
    """
    user_agent = b'/x/'
    return (
        struct.pack('>IQQ', 3, 1, 1626611891)
        + GOLDEN_NODE + GOLDEN_NODE
        + struct.pack('>Q', 7)
        + encodeVarint(len(user_agent)) + user_agent
        + encodeVarint(stream_count))


def test_hostile_version_stream_count_is_rejected_in_bounded_time():
    """
    The headline: 93 bytes, no auth, no PoW, no completed handshake.
    Pre-fix this never returned and RSS climbed 50 -> 123 MB in 6 s.
    """
    payload = hostile_version()
    assert len(payload) < 128, "the whole point is that it is tiny"

    result, still_running, elapsed = decode_within(payload, "IQQiiQlslv")
    assert not still_running, (
        "decode_payload_content never returned -- a ReceiveQueue worker is "
        "gone for the life of the process")
    assert isinstance(result.get('raised'), BMProtoInsufficientDataError), result
    assert elapsed < 1.0, elapsed


@pytest.mark.parametrize("pattern,payload,label", [
    ("l32s", encodeVarint(HOSTILE_COUNT), "inv/getdata count"),
    ("LQIQ16sH", encodeVarint(HOSTILE_COUNT), "addr count"),
    ("vvlsls", encodeVarint(1) + encodeVarint(0) + encodeVarint(HOSTILE_COUNT),
     "error banlen"),
    ("IQQiiQlslv", hostile_version(), "version stream count"),
    ("ls", encodeVarint(HOSTILE_COUNT), "bare string length"),
    ("lv", encodeVarint(HOSTILE_COUNT), "bare varint array"),
])
def test_every_unbounded_count_is_rejected(pattern, payload, label):
    """
    Every live pattern that carries an attacker-chosen count. `addr` already
    terminated pre-fix (its subpattern starts with a fixed-width Q, which
    raises struct.error) and `error` returned a garbage parse rather than
    hanging -- both must now reject explicitly instead.
    """
    result, still_running, elapsed = decode_within(payload, pattern)
    assert not still_running, "%s: decoder never returned" % label
    assert isinstance(result.get('raised'), BMProtoInsufficientDataError), (
        "%s: expected BMProtoInsufficientDataError, got %r" % (label, result))
    assert elapsed < 1.0, "%s took %.2fs" % (label, elapsed)


def test_payload_offset_can_never_outrun_payload_length():
    """
    The guard at the end of decode_payload_content was unreachable dead
    code -- the `while True` has exactly one exit, the `return` at depth 0 --
    so a parse could overrun and still return successfully. Pre-fix this
    frame returned [1, 0, b'', b''] with payloadOffset at 1.8e19.
    """
    payload = encodeVarint(1) + encodeVarint(0) + encodeVarint(HOSTILE_COUNT)
    with pytest.raises(BMProtoInsufficientDataError):
        decode(payload, "vvlsls")


def test_count_one_past_remaining_bytes_is_rejected():
    """The tight edge of the bound, from the rejecting side."""
    payload = encodeVarint(4) + b'\x01\x02\x03'
    with pytest.raises(BMProtoInsufficientDataError):
        decode(payload, "lv")


def test_bound_uses_payload_length_not_len_payload():
    """
    decode_payload_content trusts self.payloadLength, which state_bm_header
    sets from the frame header. A peer that declares a short frame but hands
    over a long buffer must not be able to parse past what it declared.
    """
    payload = encodeVarint(8) + b'\x01' * 8
    with pytest.raises(BMProtoInsufficientDataError):
        decode(payload, "lv", payload_length=4)
