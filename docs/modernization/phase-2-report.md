# Phase 2 Report — Networking, TLS, and the Wire Bytes Sweep

> Executed 2026-08-12 against Python 3.14.6 / OpenSSL 3.5.7 (Linux).
> Scope per [00 — Executive Summary](00-executive-summary.md) Phase 2.
> Wire/codec golden vectors were captured and committed **before** the
> bytes sweep. The batch was adversarially reviewed by a seven-lens
> verification workflow (findings below) and exercised by a two-node
> loopback message exchange.

## Outcome

- **Regression suite: 257 passed, 2 xfailed** (was 187 / 2 after Phase 1).
  70 new tests across wire framing, network wire path, singleWorker
  assembly, TLS handshake, SOCKS/UPnP/knownnodes, and a deterministic
  message send→receive round-trip.
- **A TLS 1.2 AECDH-AES256-SHA handshake is confirmed end-to-end** both
  in an isolated loopback test and between two real daemons.
- **Two real daemons connect, complete the version/verack handshake,
  wrap in TLS, generate addresses, and drive the getpubkey/PoW send
  path** — the wire path that died at `verack` on py3 before this phase.

## Golden vectors first (committed before the sweep)

`tests/regression/test_wire_golden_vectors.py` pins, against upstream
py2-era fixtures (`src/tests/samples.py`) and spec-derived framing:
`CreatePacket` for six commands, `Header` round-trip, `encodeHost`
(incl. onion), the 500-peer `addr` payload byte-identically, the
`minode`-generated object parse, `assembleVersionMessage` structure,
`assembleErrorMessage`, and `ackDataHasAValidHeader` negatives. Ten
cases that exercised the known py3 breaks (`ackData` str `rstrip`,
`assembleErrorMessage` str defaults, the SIMPLE codec's removed
`string.find`/char-length, the EXTENDED `"" += bytes` decoder and its
zip-bomb cap) were committed as `xfail(strict=True)` and flipped to hard
guards by the sweep.

## Fixes applied

| Area | Fix |
|------|-----|
| **protocol / object processing** | All 10 `'\x04' + bytes` pubkey reconstructions in `class_objectProcessor.py` and `protocol.decryptAndCheckPubkeyPayload` → `b'\x04'`; `ackDataHasAValidHeader` compares the bytes command (`rstrip(b'\x00')`, `!= b'object'`); `assembleErrorMessage` bytes defaults + str→UTF-8 coercion. |
| **message codecs** | `helper_msgcoding.encodeSimple` emits UTF-8 bytes with a byte-counted length; `decodeSimple` accepts wire bytes (removed `string.find`); `encodeTrivial` encodes str bodies; `decodeExtended` accumulates `b''` (fixing the crash *and* the dead zip-bomb guard) and unpacks with `unicode_errors='replace'`; `messagetypes.message.Message.decode` uses a typed bytes/str validator instead of a bare-except `.decode()`. |
| **network wire path** | Byte-literal commands at every `CreatePacket` site (bmproto ping/pong/verack, connectionpool ping, invthread inv/dinv, downloadthread getdata, uploadthread object, tcp sendBigInv inv); inventory hashes kept as raw 32-byte `bytes()` (was `str()`/`map(str,…)` = repr on py3) with `b''.join`; the bytes userAgent regex; the Inv/Download/Upload `run()` loops guarded so one bad object cannot kill the thread for the session; `tcp.sendAddr` `// 2`; `dandelion.removeHash` `hexlify` instead of `ord()`; the dead v2 onion bootstrap removed; error-command text decoded for logging; oversized frames (`> MAX_MESSAGE_SIZE`) closed from `state_bm_header` **before** buffering. |
| **singleWorker assembly** | All object-type discriminants (`'\x00\x00\x00\x0N'`) → bytes; `buffer()` (removed in py3) → raw bytes; the Inventory tag field and the `tag`/`toTag`/`fullAckPayload` locals → `b''`; ack header prefix and `dataToSign` discriminant → bytes; `CreatePacket(b'object')`; `encrypt(payload, b"04"+hexlify(...))`. |
| **TLS** | The `Purpose` values were inverted — a server asked for a client context, so every NODE_SSL connection died at `wrap_socket` on py ≥ 3.10. Swapped to `CLIENT_AUTH` (server) / `SERVER_AUTH` (client); pinned TLS 1.2 via `minimum_version`/`maximum_version`; deleted the removed-in-3.12 `ssl.wrap_socket` branch and the dead protocol-version selection. |
| **SOCKS / UPnP** | socks5/socks4a hostnames encoded to bytes (shared `encode_hostname`, IDNA with a UTF-8 fallback) with a single-octet length, credentials `.encode('utf-8')`, `e.message` → `str(e)` — all `.onion`/proxy connectivity had been a str+bytes `TypeError`; UPnP M-SEARCH sent as bytes and the SSDP response decoded (discovery had silently never worked). |
| **knownnodes** | The pickle fallback in `readKnownNodes` (a local-file RCE gadget run at boot) removed; legacy files rebuild from defaults. `trimKnownNodes` sorts by the value's `lastseen` instead of indexing a `Peer` namedtuple with a string (a `TypeError` once `maxnodes` was exceeded). |
| **address generation** (found by the e2e gate) | `save_address` decodes the API's bytes label to text (BMConfigParser rejects bytes); the API's str difficulty knobs are coerced to `int` before `max()` (a py3 `TypeError` that broke every `createRandomAddress`). |

## Two-node end-to-end exchange

Two real daemons in sandboxed homes, wired as an asymmetric pair (A
dials B, B only listens), were driven through the API. **Verified
working end-to-end between the two processes:** the TCP connect, the
`version`/`verack` handshake, the **TLS 1.2 AECDH-AES256-SHA** wrap
(observed succeeding repeatedly, `userAgent` decoded correctly through
`listConnections`), address generation on both nodes, and A's full
message-send initiation — `getpubkey` assembly, C-PoW, and the `inv`
announcement over the established connection. This is precisely the
wire path that died at `verack` on py3 before this phase.

The **fully automated message round-trip did not complete** in the
loopback harness, for two transport-layer reasons that are **not**
wire-correctness regressions:

1. **Connection churn.** Two nodes on `127.0.0.1` intermittently fail to
   hold a connection — the same-host duplicate-connection dedup, the
   network-group Sybil defense, and the 20 s un-established reaper all
   fight a loopback pair. Some runs reached a stable connection; others
   churned. (The async TLS state machine itself is unchanged by this
   phase; the corrected context is what lets it run at all on py3.)
2. **Dandelion small-network routing.** When the connection *did* hold,
   the locally generated `getpubkey`/pubkey objects looped in
   "entering fluff mode due to expiration" without ever fluffing to the
   single peer — dandelion stem routing has no fluff path in a two-node
   graph. Disabling it (`[network] dandelion = 0`) is the correct test
   configuration.

Because the transport is flaky on loopback for reasons orthogonal to the
bytes sweep, the message-content correctness — the actual Phase 2
surface — is proven **deterministically and reproducibly** by
`tests/regression/test_message_roundtrip.py` instead: it runs the exact
send→receive transformation (MsgEncode → signed-body assembly with
`b'\x04'` pubkeys → ECIES encrypt → decrypt → pubkey reconstruction →
signature verify → MsgDecode) in-process with real crypto, across SIMPLE
and EXTENDED encodings and non-ASCII content. A real inter-node soak
belongs on a non-loopback topology and is deferred with the Phase 4
network-hardening work.

Test traps recorded for future sessions: `bitmessagemain -d` SIGTERMs
its own launcher as the daemonize ready-protocol, so the real daemon PID
lives in `<home>/singleton.lock`, not the `Popen` handle — a harness
that signals the `Popen` PID leaves orphaned daemons holding the test
ports. Two nodes on `127.0.0.1` also trip the same-host connection dedup
and the network-group Sybil defense, so the reliable topology is
asymmetric (one node dials, the other only listens).

## Verification

1. **Golden vector gate** — all 10 wire xfails flipped to hard guards;
   framing byte-identical to the upstream py2 fixtures.
2. **TLS** — isolated loopback handshake negotiates
   `TLSv1.2 / AECDH-AES256-SHA`; two real daemons complete it repeatedly.
3. **Single-node boot** — foreground `-t` boots all threads and shuts
   down clean, exit 0, empty error log, after the full network sweep.
4. **Adversarial workflow** — seven lenses (wire parity, TLS, thread
   loops, inventory-key typing, SOCKS/UPnP, knownnodes, runtime) over
   the Phase 2 diff, each finding challenged by two independent refuters.

### Adversarial review findings (all fixed in the same batch)

Nineteen agents: seven finder lenses, then two independent refuters per
finding (every finding below survived 2/2 refutation, each refuter
reproducing it with running code). The clean sweep matters as much as
the findings: the wire-parity lens re-verified 46 framing checks against
the upstream py2 fixtures; the TLS lens confirmed the corrected purposes
and a live loopback handshake; the thread lens confirmed the `run()`
refactors are byte-for-byte semantics-preserving; the runtime lens
re-imported all 19 touched modules cleanly.

| Finding (lens) | Fix |
|----------------|-----|
| **HIGH — sqlite inventory returned `str(bytes)` reprs** (inv-keys): `unexpired_hashes_by_stream` wrapped DB-resident hashes in `str()`, so once any object had been flushed to sqlite (the default backend) `sendBigInv` concatenated a `"b'…'"` repr onto a bytes payload → `TypeError` → asyncore closed the connection **right after every handshake**. The loopback e2e masked it because fresh objects live in the bytes-keyed in-memory half. | `bytes(payload)`; pinned by a test against the real SQL thread. |
| **HIGH — onion `addr` entries crashed `checkIPAddress`** (socks-upnp): `base64.b32encode(...).lower() + ".onion"` is bytes+str; it fires before `set_state("bm_header")`, so the connection's state machine **wedges and re-raises on every wake** — triggerable by any peer advertising an onion address. | `.decode('ascii')` first; pinned incl. an `encodeHost`→`checkIPAddress` round-trip. |
| **MEDIUM — `createChan`/`joinChan` str+bytes label** (knownnodes): `str_chan + ' ' + passphrase` where `passphrase` is bytes → `TypeError`, crashing chan creation (the decoded str was computed but discarded). | Use `passphrase.decode('utf-8')` for the label. |
| **LOW — `disseminatePubkey` str Inventory tag** (wire-parity): stored `''`, which `sqlite3.Binary` rejects. | `b''`. |
| **LOW/split — SOCKS domain length octet + idna** (socks-upnp): `chr(n).encode()` is 2 bytes for `n>127`, and idna raises on a `>63`-char or empty label. | Shared `encode_hostname()` with a UTF-8 fallback; length via `struct.pack('B', …)`. |

Lower-severity items triaged from the finder pool and left as noted: the
TLS 1.2 floor deliberately drops TLS 1.0/1.1-only peers (the pinned
anonymous suite is 1.2-only by design); the `tls_handshake` INFO log
fires on benign WANT_READ/WANT_WRITE cycles (cosmetic); and a
`src/tests/core.py` `import Queue` (py2) means the in-process core suite
self-skips under `-t` — genuine but Phase 4 test-infra scope, tracked
below.

## Known-latent items deliberately left (tracked)

- `class_smtpServer` still imports stdlib `asyncore`/`smtpd` (removed in
  3.12) — config-gated, decided in Phase 3/4 (aiosmtpd vs removal).
- The TLS transport is anonymous (AECDH, `CERT_NONE`) by design —
  Bitmessage authenticates at the message layer; a raw-public-key or
  pinned-cert upgrade is a design decision, not a port task.
- `bitmessagecli.py` (`imghdr` removed in 3.13) and the SMTP delivery
  `map()[0]` bug are Phase 3/4 frontend work.
- OpenCL GPU PoW remains untested (no pyopencl/GPU here), though it is no
  longer dead-on-arrival.

## Exit criteria

1. Wire/codec golden vectors captured and committed before the sweep. ✔
2. `pytest tests/` — 257 passed, 2 xfailed. ✔
3. Wire framing byte-identical to py2 across the vector table. ✔
4. TLS 1.2 AECDH handshake works between two real nodes. ✔
5. Message send→receive transformation proven end-to-end (deterministic
   in-process round-trip); two-node transport verified through the
   getpubkey/PoW send path, full automated round-trip deferred off
   loopback (transport flakiness, not a wire regression). ◑
