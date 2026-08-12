# Networking

> The vendored asyncore fork, connection lifecycle, the Bitmessage wire protocol handlers, TLS, and Tor.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Networking

### Architecture at a glance

The network stack lives entirely in `src/network/` (~5,300 LOC across 27 modules) plus `src/upnp.py`. It is a **threaded asyncore design**, not asyncio: one thread runs a vendored asyncore poll loop that only moves bytes between sockets and per-connection buffers, and a set of worker threads implement the protocol on top of those buffers via queues.

`network.start()` (src/network/__init__.py:20-66) creates the singleton `BMConnectionPool` (assigned to `connectionpool.pool`, src/network/__init__.py:35-36) and starts:

| Thread | Module | Role |
|---|---|---|
| `Asyncore` (`BMNetworkThread`) | networkthread.py:9-23 | runs `pool.loop()` forever; socket I/O + connection spawning/reaping |
| `ReceiveQueue_N` (configurable count) | receivequeuethread.py:14-56 | pops a `Peer` off `receiveDataQueue`, calls `connection.process()` (protocol state machine) |
| `InvBroadcaster` (`InvThread`) | invthread.py:34-112 | drains `invQueue`, sends `inv`/`dinv`, drives Dandelion fluff/expiry |
| `Downloader` (`DownloadThread`) | downloadthread.py:14-83 | batches `getdata` requests from `objectsNewToMe` |
| `Uploader` (`UploadThread`) | uploadthread.py:14-72 | serves peers' `getdata` from `pendingUpload` |
| `AddrBroadcaster` (`AddrThread`) | addrthread.py:13-51 | relays `addr` messages (relay currently disabled at the source, see below) |
| `Announcer` (`AnnounceThread`, optional) | announcethread.py:13-44 | UDP LAN self-announcement every 60 s |

Shared queues are module globals: `invQueue`/`addrQueue` (`MultiQueue`), `portCheckerQueue`, `receiveDataQueue` (src/network/__init__.py:12-15). `dandelion_ins` is a module-global `Dandelion` instance (src/network/__init__.py:9).

> **CONFIRMED (given):** none of this currently imports on Python 3.14 — `network.bmproto` fails transitively through `bmconfigparser` (`configparser.SafeConfigParser` removed in 3.12). Everything below assumes that blocker is fixed first.

```mermaid
sequenceDiagram
    participant P as Remote peer
    participant AS as BMNetworkThread<br/>(asyncore_pollchoose loop)
    participant RQ as ReceiveQueueThread(s)
    participant DT as DownloadThread
    participant UT as UploadThread
    participant IT as InvThread

    AS->>P: TCP connect + version (tcp.py handle_connect)
    P-->>AS: version
    AS->>RQ: receiveDataQueue
    RQ->>P: verack (+ own version if inbound)
    P-->>AS: verack
    Note over RQ,P: if both advertise NODE_SSL:<br/>state tls_init → TLS 1.2 AECDH handshake (tls.py)
    RQ->>P: addr (sendAddr) + big inv (sendBigInv)
    P-->>AS: inv [hashes]
    RQ->>RQ: objectsNewToMe[hash], missingObjects[hash]
    DT->>P: getdata (random batch ≤1000)
    P-->>AS: object
    RQ->>RQ: PoW/EOL/stream checks → Inventory + objectProcessorQueue
    RQ->>IT: invQueue.put(hash)
    IT->>P: inv (fluff) / dinv (Dandelion stem) to other peers
    P-->>AS: getdata
    RQ->>UT: pendingUpload[hash]
    UT->>P: object
```

### The vendored asyncore fork (`asyncore_pollchoose.py`)

`src/network/asyncore_pollchoose.py` (1,012 lines) is a fork of stdlib `asyncore` rev 2.51 (header comment, asyncore_pollchoose.py:5) with substantial local changes. Because it is vendored, the **removal of stdlib `asyncore`/`asynchat` in Python 3.12 does not break the network stack**: every consumer imports it as `network.asyncore_pollchoose as asyncore` (networkthread.py:4, advanceddispatcher.py:8, tls.py:10, connectionpool.py:12, proxy.py:9, tcp.py:23, stats.py:6). CONFIRMED by grep: the only stdlib `import asyncore` remaining in the tree is `src/class_smtpServer.py:4` (outside this subsystem; it will `ModuleNotFoundError` on ≥3.12 and must be ported or dropped). `asynchat` is not used anywhere.

Differences from stdlib asyncore, all load-bearing:

- **Pluggable pollers**: `select_poller` (202), `poll_poller` (257), `epoll_poller` (314), `kqueue_poller` (369). `loop()` auto-selects epoll → kqueue → poll → select (444-465), so on Linux it is an epoll loop. Registration state is cached per-dispatcher in `poller_flags`/`poller_registered`/`poller_filter` so epoll/poll use `modify()` instead of re-registering (337-349); `del_channel()` defensively unregisters from every pollster type (554-583).
- **Global token-bucket rate limiting**: module globals `maxDownloadRate/downloadBucket/...` (73-80) set by `set_rates()` (109-120, called from `BMConnectionPool.__init__`, connectionpool.py:41-46). `read()`/`write()` events are gated by `can_receive()`/`can_send()` (83-106); buckets refill at the top of every `loop()` iteration (471-474). `dispatcher.readable()/writable()` refuse I/O while the bucket is below `minTx = 1500` bytes (497, 620-629).
- **Randomized event servicing order**: ready fds are processed via `random.sample(r, len(r))` (236-252, 300, 360, 421-423) — an anonymity measure so per-loop servicing order doesn't leak connection ordering.
- **StoppableThread integration**: when the socket map is empty, the poller sleeps on `current_thread().stop.wait(timeout)` (254, 306, 366, 418). This hard-requires the loop to run inside a `StoppableThread` (which defines `self.stop = threading.Event()`, threads.py:20); calling `loop()` from the main thread would raise `AttributeError`.
- **Deferred channel registration**: `set_socket()` deliberately does *not* call `add_channel()` (594-602, with an explanatory docstring); registration happens in `BMConnectionPool.addConnection()` only after `connection.pool` is assigned (connectionpool.py:126-140). This closes a race where the poll thread could fire an event on a half-constructed connection.

The fork itself is essentially Python-3-clean: `recv`/`send` return `b''` (703-712), `select.error` still aliases `OSError` in 3.14 (CONFIRMED by running it), and `random.sample` on lists is fine. `BMConnectionPool.loop()` drives it as `asyncore.loop(timeout=~2.0, count=1000)` (connectionpool.py:398-401), i.e. poll for up to ~2 s per pool iteration, then return to the pool's spawn/reap logic.

### Event loop layering: `AdvancedDispatcher`

`AdvancedDispatcher` (advanceddispatcher.py:24) adds to the raw dispatcher:

- `read_buf`/`write_buf` as `bytearray`s guarded by RLocks (35-44); `handle_read` appends up to a throttle-derived `downloadChunk` (114-138), `handle_write` sends and slices (140-146).
- A **string-keyed protocol state machine**: `process()` repeatedly dispatches to `state_<name>` methods while `len(read_buf) >= expectBytes` (76-96); `set_state(state, length, expectBytes)` consumes `length` bytes and arms the next state (98-102). Crucially, `process()` is *not* run on the asyncore thread — `TCPConnection.handle_read` pushes `self.destination` onto `receiveDataQueue` (tcp.py:316-319) and a `ReceiveQueueThread` looks the connection up and calls `process()` (receivequeuethread.py:38-45). A non-blocking `processingLock` (advanceddispatcher.py:81 with `nonBlocking()`, threads.py:37-49) prevents two receive threads from parsing the same connection concurrently.

### Connection lifecycle

**Pool** (`connectionpool.py`): `outboundConnections` keyed by `Peer`, `inboundConnections` keyed by `Peer` or bare host, plus `listeningSockets` and `udpSockets` (47-50). Each `pool.loop()` pass (249-431):

1. **Spawning**: while established outbound < `maxoutboundconnections`, pick candidates via `chooseConnection()` (313-314) — respecting `trustedPeer` (27-38), rejecting self (324), duplicate hosts, and peers in the same `protocol.network_group()` (Sybil defence, 326-340). Proxy class is chosen per config: `TCPConnection`, `Socks5BMConnection`, or `Socks4aBMConnection`, with a separate onion proxy for `.onion` hosts (343-353).
2. **Bootstrap**: when no usable known nodes, `startBootstrappers()` connects to `bootstrap8080/8444.bitmessage.org` or, under SOCKS5, randomly to `quzwelsuziwqgpt2.onion` (215-247). SUSPECTED-dead: that is a **v2 onion address**; Tor removed v2 support in 2021, so the onion bootstrap path can never succeed.
3. **Listening/UDP**: lazily starts `TCPServer` and `UDPSocket`s per the `network.bind` config (364-396). `TCPServer` retries binding on random ports and persists the port change (tcp.py:440-455); `handle_accept` enforces a max-connections cap and wraps the socket in `TCPConnection(sock=...)` (tcp.py:467-491).
4. **Reaping**: pings after 20 s silence for un-established connections / `idleTimeout` (default 300 s) for established ones (403-417 — note the `ping` is built with `CreatePacket('ping')`, connectionpool.py:417, broken on Py3, see below), then removes anything not accepting/connecting/connected or in state `close` (418-431).

**Peer choice** (`connectionchooser.py:34-91`): `portCheckerQueue` entries first; then with p=0.5 a locally discovered LAN peer; otherwise up to 50 draws from `knownNodes[stream]` accepted with probability `0.05/(1-rating)`, with onion peers boosted and raw IPs rejected when `onionservicesonly` is set.

**SOCKS** (`proxy.py`, `socks4a.py`, `socks5.py`): `Proxy.__init__` connects to the *proxy* address rather than the destination (proxy.py:109-130), with proxy/auth held as class attributes so config changes apply globally (46-107). The SOCKS handshakes are `state_*` machines (`state_init → auth_1 → auth_done → pre_connect → proxy_addr_* → proxy_port → proxy_handshake_done`, socks5.py:50-156). `Socks5BMConnection`/`Socks4aBMConnection` are MRO diamonds over `TCPConnection` that send the Bitmessage `version` once `state_proxy_handshake_done` fires (tcp.py:345-390). Tor support is just SOCKS5-with-remote-DNS to the Tor SocksPort; there is no `stem`-based control-port integration in this subsystem.

**Handshake**: outbound `handle_connect` sends `version` (tcp.py:296-314). `bm_command_version` parses (`decode_payload_content("IQQiiQlslv")`), runs `peerValidityChecks` (protocol ≥3, |time offset| ≤ 3600, shared streams, duplicate/self detection via the 8-byte nonce; bmproto.py:605-686), replies `verack` (and `version` if inbound), and if both sides advertise `NODE_SSL` (protocol.py:58) sets the next state to `tls_init` (bmproto.py:594-602). `state_connection_fully_established` (tcp.py:173-210) then marks the peer good in knownnodes, may add it as a Dandelion stem, and sends `addr` + a full inventory dump (`sendBigInv`, tcp.py:251-294, chunked at `MAX_OBJECT_COUNT - 1`).

### Wire protocol handlers (`bmproto.py`, `bmobject.py`)

- Framing: `Header = Struct('!L12sL4s')` — magic, NUL-padded command, length, SHA-512[:4] checksum (protocol.py:88; `CreatePacket` protocol.py:316-324). `state_bm_header` validates magic (resyncing 1 byte at a time on mismatch for UDP, closing for TCP — bmproto.py:102-121); `state_bm_command` verifies the checksum then dispatches to `bm_command_<name>` by reflection (bmproto.py:123-173). Commands before full establishment other than `error`/`version`/`verack` are rejected (130-135).
- Payload parsing is a home-grown pattern interpreter `decode_payload_content()` with a manual parser stack (bmproto.py:207-332) — varints, big-endian ints, strings, `net_addr`s, nested arrays. It is the single most fragile piece of the subsystem (an explicit `pylint: disable=too-many-branches,too-many-statements`).
- **inv/getdata/object flow**: `inv`/`dinv` → `_command_inv` (bmproto.py:365-388) → `ObjectTracker.handleReceivedInventory` records the hash in the per-connection `objectsNewToMe` (`RandomTrackingDict`) and the global `missingObjects` map (objectracker.py:87-98). `DownloadThread` requests random batches (`objectsNewToMe.randomKeys()`, downloadthread.py:57) — `RandomTrackingDict` (src/randomtrackingdict.py:13-132) exists precisely so requests are randomized (anonymity) with pending-count/timeout tracking (maxPending=10, 60 s). Incoming `object` (bmproto.py:402-468) builds a `BMObject`, checks PoW / TTL sanity (±28 d/-3 h, bmobject.py:45-93) / stream membership / duplicates, size-caps the payload at 256 kB (`MAX_OBJECT_PAYload_SIZE`, protocol.py:46), stores it in `state.Inventory`, hands it to `objectProcessorQueue`, and re-advertises via `invQueue`. `getdata` populates `pendingUpload` (bmproto.py:348-363), serviced by `UploadThread` (uploadthread.py:25-72). Requests for objects we never offered trigger `antiIntersectionDelay`, the timing defence against intersection attacks (tcp.py:124-155, uploadthread.py:47-63).
- **addr**: `bm_command_addr` inserts into knownnodes with sanity limits (bmproto.py:473-509); note onward relaying is *commented out* ("DISABLED TO WORKAROUND FLOOD/LEAK", bmproto.py:504-508), so `AddrThread` currently only drains an almost-always-empty queue. `sendAddr` at establishment shares ≤1000 recent addresses (tcp.py:212-249).
- **UDP** (`udp.py`): same `BMProto` parser over a datagram socket, but every command except `addr`/`error`/`object` is stubbed to no-ops (udp.py:66-117); `addr` is only honoured from **local** source IPs and feeds `state.discoveredPeers` (79-102) — this is the LAN peer-discovery mechanism, paired with `AnnounceThread` broadcasting our own port (announcethread.py:32-44, `handle_write` sends to `('<broadcast>', 8444)`, udp.py:144-151).

### Dandelion (`dandelion.py`)

Stem-phase routing for source-anonymity: locally generated or `dinv`-received objects live in `hashMap` mapped to a stem child connection with a Poisson fluff deadline (`10 s + Exp(mean 30 s)`, dandelion.py:11-18, 40-47, 63-70). At most `MAX_STEMS = 2` stem children, reshuffled every 600 s from outbound connections (192-208). `InvThread` decides per object: with probability `100 - dandelion` percent (config `network/dandelion`) it fluffs; otherwise it sends `dinv` only to the stem child, and only if that child advertises `NODE_DANDELION` (invthread.py:80-91). Loop/cycle detection: receiving the full object for a hash we hold in stem mode kicks it to fluff (bmproto.py:453-456). Stem membership is maintained on connection up/down (`maybeAddStem`/`maybeRemoveStem`, tcp.py:206, 337). Dandelion is force-disabled without outbound connections (dandelion.py:53-61).

### knownnodes / stats / multiqueue

- `knownnodes.py`: per-stream dicts `{Peer: {lastseen, rating, self}}` guarded by an RLock (24-27). Persistence is JSON with a legacy-pickle fallback reader (64-108, 173-186). Ratings move ±0.1 in [-1, 1]; nodes are forgotten after 28 days, or 3 h below rating -0.5 (198-291). Hard-coded `DEFAULT_NODES` seed IPs (46-56). **CONFIRMED latent bug** (predates the port): `trimKnownNodes` sorts the dict's `Peer` keys with `key=lambda x: x['lastseen']` — indexing a namedtuple with a string raises `TypeError` the moment `maxnodes` is exceeded (knownnodes.py:233-239).
- `stats.py` derives up/down speeds from the fork's global `sentBytes`/`receivedBytes` counters (stats.py:33-70).
- `MultiQueue` (multiqueue.py:11-49) is a `Queue` sharded into 10 random deques with rotating retrieval — inv/addr announcements are deliberately batched and reordered (~10 s spread) to decorrelate arrival time from relay time.

### UPnP (`src/upnp.py`)

A self-contained SSDP + SOAP implementation: multicast `M-SEARCH` for `InternetGatewayDevice` (upnp.py:312-325), parse the rootDesc XML for `WANIPConnection`/`WANPPPConnection` (94-129, via `defusedxml`), then `AddPortMapping` over raw `http.client` SOAP (131-203), retrying up to 50 external ports and persisting `extport` to config (327-351). It waits for the asyncore listener to bind before mapping (233-243) and registers the router's external IP as a self peer in knownnodes (264-275). **CONFIRMED Py3 breakage**: `self.sock.sendto(ssdpRequest, ...)` sends a `str` (upnp.py:315-323) → `TypeError` on Py3, swallowed by the bare `except` — so discovery silently never happens; and `Router.__init__` splits the `bytes` SSDP response with a `str` separator (`ssdpResponse.split('\r\n')`, upnp.py:98). Both must be fixed together (encode the request, decode the response).

### TLS specifics (`tls.py`) under Python 3.14 / OpenSSL 3.5

What the protocol negotiates, by design:

- **TLS 1.2 only**, cipher pinned to the single suite `AECDH-AES256-SHA@SECLEVEL=0` (tls.py:35-41), curve pinned to `secp256k1` (tls.py:74). TLS 1.3 is explicitly disabled (`OP_NO_TLSv1_3`, tls.py:83-84) because the anonymous suite and the pinned curve don't exist in 1.3.
- **No peer authentication whatsoever**: AECDH is an *anonymous* (unauthenticated) key exchange; `check_hostname = False`, `verify_mode = ssl.CERT_NONE` (tls.py:75-76). The `sslkeys/cert.pem` paths (tls.py:51-54) are unused on the modern code path — anon ciphers need no certificate. This is deliberate (Bitmessage authenticates at the message layer; TLS is only passive-eavesdropping protection) but means the transport is MITM-able by design — worth an explicit note in the design doc.
- Handshake is integrated into the state machine: `state_tls_init` wraps the socket with `do_handshake_on_connect=False`, `state_tls_handshake` idles while `handle_read`/`handle_write` drive `do_handshake()` through WANT_READ/WANT_WRITE (tls.py:63-105, 141-236); on success the dispatcher swaps `self.socket` for the SSL socket and re-registers the fd (tls.py:228-231). `readable()` accounts for data buffered inside the SSL object that poll can't see (`sslSocket.pending()`, tls.py:131-135).

What I verified on the target runtime (Python 3.14.6, OpenSSL 3.5.7):

- **CONFIRMED: OpenSSL 3.5 can still do the cipher.** `set_ciphers("AECDH-AES256-SHA@SECLEVEL=0")` and `set_ecdh_curve("secp256k1")` both succeed, and a loopback handshake using tls.py's exact context recipe (with corrected purposes, below) negotiates `TLSv1.2 / AECDH-AES256-SHA`. So interop with old peers is salvageable — *if* both endpoints allow `SECLEVEL=0`; a remote built without anon ciphers will fail the handshake, and there is **no non-TLS fallback** once both sides advertised `NODE_SSL` (handshake failure → `handle_close`, tls.py:155-161, 194-205).
- **CONFIRMED BUG — TLS is completely broken on Python ≥3.10 as written.** tls.py:70-72 passes `purpose=ssl.Purpose.SERVER_AUTH if self.server_side else ssl.Purpose.CLIENT_AUTH` — this is **inverted** (`Purpose.SERVER_AUTH` builds a *client-side* context). Since Python 3.10, `create_default_context` returns side-locked `PROTOCOL_TLS_CLIENT`/`PROTOCOL_TLS_SERVER` contexts; I reproduced the failure live with tls.py's exact code: both ends raise `SSLError: Cannot create a client socket with a PROTOCOL_TLS_SERVER context` at `wrap_socket`. On Python 2 / ≤3.9 the purpose only affected default cert loading, so the inversion was latent. Fix: swap the two `Purpose` values (my corrected-purpose test handshake succeeded).
- **Deprecated/removed ssl API in this file**: `ssl.wrap_socket` (module-level) was **removed in Python 3.12** — the `else` branch tls.py:89-93 is unreachable on Py3 (the `sys.version_info >= (2, 7, 9)` guard is always true) but should be deleted, as should the `PROTOCOL_TLS`/`PROTOCOL_SSLv23`/`PROTOCOL_TLSv1` selection block (tls.py:19-31; those constants still exist in 3.14 but are deprecated and the variable is only consumed by the dead branch). `OP_NO_SSLv2/OP_NO_SSLv3/OP_NO_TLSv1_3` emit `DeprecationWarning` on 3.12+ (CONFIRMED at runtime) — migrate to `context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2`, which also survives the fact that plain `context.options =` assignment (tls.py:80-82) wipes the defaults set by `create_default_context`.

### Python 2→3 issues specific to this subsystem

The module is a Py2 codebase with *partial* Py3 patches (`bytes(ip)` at bmproto.py:478, `bytes(host[...])` at bmproto.py:193-198, byte-literal commands inside protocol.py). The wire path still has hard Py3 breaks. All semantics below were CONFIRMED against Python 3.14.6 (each bullet's failure mode was reproduced in the interpreter); the specific call sites were confirmed by reading the code:

1. **`CreatePacket` with `str` command → `struct.error`** ("argument for 's' must be a bytes object" for the `12s` field). protocol.py's own helpers use `b'addr'`/`b'version'`/`b'error'` (protocol.py:345, 429, 443), but the network layer passes `str` everywhere: `'ping'` connectionpool.py:417, `'pong'` bmproto.py:526, `'verack'` bmproto.py:580, `'inv'` tcp.py:263-264 and invthread.py:95-98, `'dinv'` invthread.py:101-104, `'getdata'` downloadthread.py:75, `'object'` uploadthread.py:55-56. Net effect: the outgoing `version` works, but the **`verack` reply crashes — no connection can ever complete** on Py3.
2. **`assembleErrorMessage` concatenates `str` `errorText` onto a `bytes` payload** (protocol.py:432-443, `payload += errorText`) → `TypeError: can't concat str to bytes`. Every rejection path in `peerValidityChecks` calls it (bmproto.py:608, 616, 626, 638, 650, 671, 678).
3. **Handshake regex on bytes**: `re.match(r'^/[a-zA-Z]+...' , self.userAgent)` (bmproto.py:582-583) — `userAgent` is a `bytearray` slice of the payload; a `str` pattern against bytes raises `TypeError: cannot use a string pattern on a bytes-like object` (reproduced). This fires on *every* received `version`.
4. **Inventory-hash key-type corruption** — the Py2 idiom `str(bytearray)` returns the raw bytes on Py2 but the *repr* (`"bytearray(b'...')"`) on Py3 (reproduced): `_command_inv` iterates `map(str, items)` (bmproto.py:381) and `bm_command_getdata` keys `pendingUpload[str(i)]` (bmproto.py:362), while everything else (`state.Inventory` — sqlite backend needs real bytes for `sqlite3.Binary`, storage/sqlite.py:36 — `missingObjects`, `dandelion_ins.hashMap`) uses raw 32-byte keys. Consequences: `DownloadThread` does `payload.extend(chunk)` on a `str` chunk → `TypeError` **kills the Downloader thread permanently** (downloadthread.py:69, no exception guard in `run`); `UploadThread` gets `KeyError` on `state.Inventory[chunk]` for every request → treats every peer as attacking (`antiIntersectionDelay`) and **never uploads** (uploadthread.py:55-63).
5. **`InvThread` joins bytes hashes with a str separator**: `''.join(fluffs)` / `''.join(stems)` (invthread.py:98, 104) → `TypeError: sequence item 0: expected str instance, bytes found` (reproduced) — kills the InvBroadcaster thread.
6. **SOCKS str/bytes concatenation** — `TypeError` on Py3: username/password auth appends config `str`s to packed bytes (socks5.py:70-73); SOCKS5 remote-DNS connect appends the `str` hostname to bytes (socks5.py:180-181) — i.e. **all `.onion`/Tor connections break** (IP-literal SOCKS survives via the `inet_aton` path, socks5.py:173-174); same pattern in the resolver (socks5.py:211-212, which also does `str(self.host)`) and SOCKS4a (`self._auth[0]`, `self.destination[0] + chr(0)…`, socks4a.py:104, 107, 135-136).
7. **Dandelion debug logging**: `ord(i) for i in hashId` (dandelion.py:89) — iterating bytes yields `int`s; `ord(int)` raises `TypeError` (reproduced) whenever DEBUG logging is on and an object fluffs.
8. **`sendAddr` float count**: `maxAddrCount / 2` is a float on Py3 and `random.sample(filtered, 250.0)` raises `TypeError` (reproduced) — triggers once >250 fresh nodes exist for a substream (tcp.py:240-244). SUSPECTED-intermittent (data-dependent).
9. **UPnP**: items in the UPnP section above (sendto of `str`, splitting `bytes` with `str`).
10. **knownnodes legacy pickle**: `pickle.load(source)` of a Py2-era `knownnodes.dat` without `encoding='bytes'` (knownnodes.py:97-108); `UnpicklingError`/decode errors are not in the enclosing `except (IOError, OSError, KeyError, EOFError)` (knownnodes.py:183) so a legacy file would crash `network.start()`. SUSPECTED (needs a legacy file to confirm).

Things that are already Py3-correct and shouldn't be "fixed": `Header.unpack` on `bytearray` slices, command decode (`.rstrip(b'\x00').decode('ascii','replace')`, bmproto.py:106), `bytearray` buffer arithmetic in `AdvancedDispatcher`, the vendored asyncore itself, `six.moves.queue` usage (six 1.17 is installed).

### Top risks / action items (ranked)

1. **[Blocker, CONFIRMED] Py3 wire-path crashes make the node non-functional even after the import blockers are fixed**: `str` commands in `CreatePacket` (connectionpool.py:417, bmproto.py:526/580, tcp.py:263, invthread.py:95-104, downloadthread.py:75, uploadthread.py:55), `re.match` on bytes userAgent (bmproto.py:582), `assembleErrorMessage` str concat (protocol.py:432-443). Handshake dies at `verack`. Fix as one batch: byte-literal commands + `re.match` on a bytes pattern + bytes error text.
2. **[Blocker, CONFIRMED] Inventory-hash key corruption** (`map(str, items)` bmproto.py:381, `str(i)` bmproto.py:362) plus downstream `TypeError`s that permanently kill `DownloadThread`/`InvThread` (downloadthread.py:69, invthread.py:98/104). Replace `str()` with `bytes()` and join with `b''`; add crash guards to the worker `run()` loops.
3. **[Blocker, CONFIRMED] TLS purpose inversion** (tls.py:70-72) — every NODE_SSL connection fails on Python ≥3.10 with "Cannot create a client socket with a PROTOCOL_TLS_SERVER context". Swap the `Purpose` values; the AECDH/secp256k1/TLS1.2 recipe itself still works on OpenSSL 3.5.7 (verified end-to-end). While there: delete the `ssl.wrap_socket` dead branch (removed in 3.12) and replace `OP_NO_*` with `minimum_version`/`maximum_version`.
4. **[High, CONFIRMED] Tor/SOCKS hostname paths broken on Py3** (socks5.py:180-181, socks4a.py:107, auth at socks5.py:72-73) — all `.onion` connectivity fails with `TypeError`. Also SUSPECTED-dead v2 onion bootstrap address (connectionpool.py:229) should be removed regardless.
5. **[High, CONFIRMED] UPnP silently dead on Py3** (`sendto` of `str`, upnp.py:323; bytes/str split, upnp.py:98) — no port mapping, degraded inbound connectivity, and the failure is swallowed by bare `except`.
6. **[Medium, security posture] TLS provides no peer authentication** (anonymous AECDH, `CERT_NONE`, SHA-1 CBC suite at `SECLEVEL=0`, tls.py:39/75-76) — acceptable historically but should be documented and eventually upgraded (e.g. TLS 1.3 + raw-public-key or certificate pinning tied to the node ID); also a compatibility cliff with peers whose OpenSSL builds exclude aNULL ciphers, since there is no plaintext fallback after `NODE_SSL` is advertised.
7. **[Medium, CONFIRMED] `class_smtpServer.py:4` still imports stdlib `asyncore`** (removed in 3.12) — port it to `network.asyncore_pollchoose` or make the SMTP server optional.
8. **[Low, CONFIRMED] `knownnodes.trimKnownNodes` TypeError** on namedtuple string-index (knownnodes.py:233-239); **[Low, SUSPECTED]** legacy-pickle `knownnodes.dat` crash path (knownnodes.py:97-108, 183) and `sendAddr` float `random.sample` count (tcp.py:242) — data-dependent, fix opportunistically with the Py3 batch.
