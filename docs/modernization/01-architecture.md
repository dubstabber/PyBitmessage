# Architecture & Core Logic

> How PyBitmessage boots, its thread/queue model, storage, config, and the end-to-end send/receive data flow.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Architecture & Core Logic

### 1. Process & entry model

**Launcher chain.** The repo-root `pybitmessage` is a git symlink to `src/` (materialized on this checkout as a 3-byte file containing `src`), which is how `from pybitmessage import ...` resolves against the source tree. There is also a legacy installed-launcher script `src/pybitmessage` that is pure Python 2 (`#!/usr/bin/python2.7`, uses `execfile` and `pkg_resources`) — dead code on py3 (src/pybitmessage:1,11). The real entry point is `src/bitmessagemain.py` (`main()` at src/bitmessagemain.py:373).

**Startup sequence** (`Main.start`, src/bitmessagemain.py:88):

1. `pathmagic.setup()` — `chdir`s into `src/` and prepends it to `sys.path` so the flat, non-package-relative imports (`import state`, `import queues`…) work (src/pathmagic.py:8-13, called at src/bitmessagemain.py:23). This is why the codebase can be imported both flat and as the `pybitmessage` package (the try/except dual-import idiom appears everywhere, e.g. src/class_sqlThread.py:15-30).
2. `depends.check_dependencies()` (src/bitmessagemain.py:25-26).
3. **Config load happens as an import side effect**: `from debug import logger` triggers `helper_startup.loadConfig()` at module import time (src/debug.py:48) — a booby trap for any refactor; nothing works (not even `state.appdata`) until `debug` is imported.
4. CLI parsing: `-d/--daemon`, `-c/--curses`, `-t/--test` (src/bitmessagemain.py:97-133). `daemon` can also come from config (src/bitmessagemain.py:94).
5. Single-instance enforcement: `state.thisapp = singleinstance("", daemon)` (src/bitmessagemain.py:152) — an `fcntl.lockf`-based lock file `singleton.lock` in the appdata dir (src/singleinstance.py:29-30, 66-72; Windows branch at 46-64). Note: distinct from `src/singleton.py`, which is a `@Singleton` class decorator used elsewhere.
6. Daemon mode: classic double-fork + `setsid` + fd redirection in `Main.daemonize()` (src/bitmessagemain.py:279-331), with lock re-acquisition dance across forks.
7. Threads started in order: `sqlThread` (non-daemon) → `Inventory` init (src/bitmessagemain.py:170-176) → if `state.enableObjProc`: `addressGenerator`, `singleWorker`, `objectProcessor` (non-daemon), optional `smtpDeliver`/`smtpServer` (daemon mode only), optional `api.singleAPI` (src/bitmessagemain.py:178-219) → `singleCleaner` (221-225) → if `state.enableNetwork`: `network.start(config, state)` + optional `upnp.uPnPThread` (227-235).
8. UI selection: `-c` → `bitmessagecurses.runwrapper()`; default → `bitmessageqt.run()` (src/bitmessagemain.py:239-248); daemon mode loops on `state.shutdown == 0` (255-262). Without PyQt and without `-d`/`-c` it refuses to start (138-150). The Kivy UI is *not* reachable from `bitmessagemain.py`: `src/main.py` is a separate "Mock kivy app with mock threads" entry (src/main.py:4) driving `bitmessagekivy/mpybit.py` with a `FakeAddressGenerator` and mock network — it is a UI prototype, not a full node.

Two "component control flag" groups gate the subsystems: `state.enableNetwork / enableObjProc / enableAPI / enableGUI` (src/state.py:24-31), letting tests run object processing without networking, etc.

### 2. Thread model

All application threads are `threading.Thread` subclasses; most inherit `network.threads.StoppableThread`, which adds a `stop` Event and `stopThread()` (src/network/threads.py:9-27). `src/threads.py` is just the aggregator re-exporting the five "synchronous" threads plus `printLock` and the `prctl` thread-naming hack (src/threads.py:18-22, 35-40, 43).

| Thread (class) | File | Role |
|---|---|---|
| `sqlThread` ("SQL") | src/class_sqlThread.py:33 | Sole owner of the sqlite connection to `messages.dat` (:47). Creates/migrates schema (:57-89, versions up to 11 at :84), then loops forever popping SQL strings from `helper_sql.sqlSubmitQueue`, executing, pushing `(fetchall, rowcount)` to `sqlReturnQueue` (:585-624). Special string commands: `commit`, `exit`, `movemessagstoprog`/`...appdata`, `deleteandvacuume` (:540-583). Calls `os._exit(0)` on disk-full. Non-daemon: must be told to exit. |
| `addressGenerator` | src/class_addressGenerator.py:21 | Consumes `addressGeneratorQueue`; generates random or deterministic ECC keypairs via `highlevelcrypto` (:178-268), writes them into `keys.dat` via `config.set`/`config.save()` (:59-67), registers cryptors in `shared.myECCryptorObjects` (:72), returns results to the API through `apiAddressGeneratorReturnQueue` (:213, :331-334). |
| `singleWorker` | src/class_singleWorker.py:48 | The PoW/dissemination worker. On start waits for `sql_ready` (:69), rebuilds `state.neededPubkeys` and `state.ackdataForWhichImWatching` from the `sent` table (:75-119), self-seeds `sendmessage`/`sendbroadcast`/`sendOnionPeerObj` (:137-143), then dispatches commands from `workerQueue` (:147-186): `sendmessage`, `sendbroadcast`, `doPOWForMyV2Pubkey`, `sendOutOrStoreMyV3Pubkey`, `sendOutOrStoreMyV4Pubkey`, `sendOnionPeerObj`, `resetPoW`, `stopThread`. |
| `objectProcessor` | src/class_objectProcessor.py:41 | The only consumer of `objectProcessorQueue`. On init reloads own-key cryptors (`shared.reloadMyAddressHashes()`, :52-53) and restores the queue from the `objectprocessorqueue` table (crash persistence, :59-63). Dispatches by object type: `processgetpubkey/processpubkey/processmsg/processbroadcast/processonion` (:77-90). On shutdown persists unprocessed objects back to sql and sets `state.shutdown = 2` as the handshake with `doCleanShutdown` (:119-133, src/class_objectProcessor.py:131). |
| `singleCleaner` | src/class_singleCleaner.py:41 | 300 s timer loop (:44): flushes in-memory inventory to disk (:71), expires inventory/pubkeys/knownnodes rows, resends msgs/getpubkeys with exponential backoff (docstring :1-19, resend logic :147-186), forces `gc.collect()` (:145). |
| `smtpDeliver` | src/class_smtpDeliver.py:21 | Daemon-mode only: **replaces the GUI as the consumer of `UISignalQueue`** (:42) and forwards `displayNewInboxMessage` events to an SMTP URL from `bitmessagesettings/smtpdeliver`. |
| `smtpServer` | src/class_smtpServer.py:181 | Daemon-mode-only inbound SMTP→Bitmessage gateway; `run()` is `asyncore.loop(1)` on **stdlib** `asyncore`/`smtpd` (:4, :10, :193). |
| `singleAPI` | src/api.py:185 | XML-RPC/JSON-RPC server thread (see §6). |
| `uPnPThread` | src/upnp.py | Optional port-mapping thread (started at src/bitmessagemain.py:232-235). |
| **Network threads** started by `network.start()` (src/network/__init__.py:20-66): | | |
| `BMNetworkThread` ("Asyncore") | src/network/networkthread.py:9 | Runs the event loop of the **vendored** asyncore fork (`asyncore_pollchoose`) over all sockets in `BMConnectionPool` (:17-21). |
| `ReceiveQueueThread` × N (default 3, default.ini:33-34) | src/network/receivequeuethread.py:14 | Pops connection addresses from `receiveDataQueue` (:24) and calls the connection's protocol state machine (`bmproto`) to parse buffered data. |
| `InvThread` | src/network/invthread.py:34 | Drains `invQueue`, batches `inv`/`dinv` announcements to peers, handling dandelion stem vs fluff (:56-94). |
| `DownloadThread` | src/network/downloadthread.py:41 | Issues `getdata` for hashes in `objectracker.missingObjects` (:10). |
| `UploadThread` | src/network/uploadthread.py | Serves requested objects to peers. |
| `AddrThread` | src/network/addrthread.py | Gossips peer addresses from `addrQueue`. |
| `AnnounceThread` | src/network/announcethread.py | UDP LAN self-announcement (started only if `udp` enabled, src/network/__init__.py:63-66). |

Shutdown is orchestrated by `shutdown.doCleanShutdown()` (src/shutdown.py:18): sets `state.shutdown = 1`, pokes the objectProcessor with `checkShutdownVariable`, calls `stopThread()` on every `StoppableThread`, saves knownnodes, flushes inventory, waits for objectProcessor to bump `state.shutdown` to 2, then stops SQL last.

### 3. Inter-thread communication

Everything is CSP-style `Queue` plumbing plus a bag of module-level shared state; there are almost no locks outside `helper_sql.sql_lock`, `SqliteInventory.lock`, and `printLock`.

Queues in `src/queues.py`:
- `workerQueue` (:36) — commands to `singleWorker` (producers: Qt UI src/bitmessageqt/__init__.py:2289,2326; API src/api.py:1243,1284; objectProcessor; singleCleaner).
- `UISignalQueue` (:37) — fan-in of UI events; consumer is Qt's `UISignaler` QThread (src/bitmessageqt/uisignaler.py:23), Kivy's `uikivysignaler`, or `smtpDeliver` in daemon mode. In pure daemon mode with no consumer it just accumulates (singleCleaner clears it when > 100 pending, src/class_singleCleaner.py:79).
- `addressGeneratorQueue` (:38) + `apiAddressGeneratorReturnQueue` (:44) — request/response pair between API/UI and `addressGenerator`.
- `objectProcessorQueue` (:41) — a subclassed `Queue` with a byte-size cap of 32 MB that blocks producers via `time.sleep(1)` polling (src/queues.py:9-27).
- `excQueue` (:46) — thread exception reporting.

SQL RPC pair in `src/helper_sql.py`: `sqlSubmitQueue`/`sqlReturnQueue` guarded by `sql_lock` so a query and its reply can't interleave (:24-37, sqlQuery :40-61). `sql_ready` is an Event set by sqlThread after migration, awaited by singleWorker, objectProcessor and the API server (src/helper_sql.py:33-37, src/api.py:236).

Network-side queues live in `src/network/__init__.py:12-15`: `invQueue` and `addrQueue` (both `MultiQueue`, a random-spraying multi-deque queue, src/network/multiqueue.py:11), `portCheckerQueue`, `receiveDataQueue`.

Shared state: `src/state.py` (globals: `shutdown`, `neededPubkeys`, `ackdataForWhichImWatching`, feature flags, and `state.Inventory` which is a `Placeholder` until `bitmessagemain` assigns it, src/state.py:73-96) and `src/shared.py` (decrypted-key caches `myECCryptorObjects` / `MyECSubscriptionCryptorObjects` / `myAddressesByHash` / `myAddressesByTag`, src/shared.py:28-34, populated from keys.dat by `reloadMyAddressHashes` :77-125, which also polices keys.dat file permissions :123-125, 161-218).

```mermaid
flowchart LR
    subgraph UI["UI / API"]
        QT[bitmessageqt / curses]
        API[singleAPI thread<br/>api.py]
    end
    subgraph Core["core threads"]
        AG[addressGenerator]
        SW[singleWorker<br/>PoW + assemble]
        OP[objectProcessor]
        SC[singleCleaner]
        SQL[sqlThread<br/>messages.dat]
    end
    subgraph Net["network package"]
        ASY[BMNetworkThread<br/>asyncore_pollchoose loop]
        RQ[ReceiveQueueThread xN<br/>bmproto parsing]
        INV[InvThread]
        DL[DownloadThread]
        UL[UploadThread]
        ADR[AddrThread]
    end
    QT -- workerQueue --> SW
    API -- workerQueue --> SW
    QT -- addressGeneratorQueue --> AG
    API -- addressGeneratorQueue --> AG
    AG -- apiAddressGeneratorReturnQueue --> API
    ASY -- receiveDataQueue --> RQ
    RQ -- objectProcessorQueue --> OP
    RQ -- "state.Inventory[hash]=..." --> SQL
    SW -- invQueue --> INV
    RQ -- invQueue --> INV
    OP -- workerQueue --> SW
    OP -- UISignalQueue --> QT
    SW -- UISignalQueue --> QT
    Core -- "sqlSubmitQueue / sqlReturnQueue<br/>(helper_sql, sql_lock)" --> SQL
```

### 4. Storage layer

- **`messages.dat`** (sqlite3, in appdata): sole connection owned by sqlThread (src/class_sqlThread.py:47). Schema created inline (not from `src/sql/` at runtime — those `.sql` files at src/sql/init_version_*.sql mirror the migrations for docs/tests): `inbox`, `sent`, `subscriptions`, `addressbook`, `blacklist`, `whitelist`, `pubkeys`, `inventory`, `settings`, `objectprocessorqueue` (src/class_sqlThread.py:57-89). Migration is an if-ladder keyed on `settingsversion`/`settings.version` up to version 11 (:101 ff.). A custom sqlite function `enaddr` wraps `addresses.encodeAddress` (:625-630).
- **Inventory** (the DHT-ish object store of all live network objects): `state.Inventory` is a facade (src/inventory.py:19) delegating to a backend chosen by config `[inventory] storage` (src/inventory.py:25-26; default `sqlite`, src/default.ini:40-41). `SqliteInventory` (src/storage/sqlite.py:12) is a write-back cache: new objects go to an in-RAM dict `_inventory`, `flush()` bulk-INSERTs them into the `inventory` table through helper_sql (src/storage/sqlite.py:103-118), called by singleCleaner every 5 min and at shutdown (src/class_singleCleaner.py:71, src/shutdown.py:43). An alternative `FilesystemInventory` exists (src/storage/filesystem.py). Base contract is `InventoryStorage`, a `MutableMapping` of `hash → InventoryItem(type, stream, payload, expires, tag)` (src/storage/storage.py:13-16).
- **`keys.dat`** is *both* config store and wallet (see §5). **`knownnodes.dat`** is JSON (src/network/knownnodes.py:64-75) with a legacy pickle fallback (:97-104).
- Persistence of in-flight work: unprocessed network objects survive restart via the `objectprocessorqueue` table (src/class_objectProcessor.py:59-63, 119-133); outgoing messages live as status rows in `sent` (`msgqueued`, `awaitingpubkey`, `msgsent`…), which is what makes `singleWorker`/`singleCleaner` retries idempotent across restarts (src/class_singleWorker.py:75-86, src/class_singleCleaner.py:87-118).

### 5. Config

`BMConfigParser` **subclasses `configparser.SafeConfigParser`** obtained through `six.moves` (src/bmconfigparser.py:11,18,22) — CONFIRMED broken on Python 3.14: `AttributeError: module 'configparser' has no attribute 'SafeConfigParser'` (removed in 3.12; verified by importing under 3.14.6). Since `bmconfigparser` is imported by `debug`, `protocol`, `state`-adjacent modules and nearly everything else, this single line takes down the whole import graph. Additionally src/bmconfigparser.py:176-177 aliases `read_file = readfp`; `readfp` was also removed in 3.12 (SUSPECTED secondary break once the subclass is fixed).

- Layered read: `config.read()` always loads baked-in defaults from `src/default.ini` first, then overlays the user file (src/bmconfigparser.py:106-111).
- `loadConfig()` search order: explicit `state.appdata` → portable mode (`keys.dat` next to the executable, src/helper_startup.py:57-62) → OS appdata dir (`BITMESSAGE_HOME`/`XDG_CONFIG_HOME` aware, src/paths.py:35-57) → create fresh (src/helper_startup.py:45-122); sets `config_ready` Event which sqlThread waits on (src/class_sqlThread.py:46).
- `keys.dat` is the wallet: each address is a `[BM-...]` section holding `privsigningkey`/`privencryptionkey` in WIF (written by addressGenerator, src/class_addressGenerator.py:59-67; read back via `config.addresses()`, src/bmconfigparser.py:113-118). `config.save()` writes atomically-ish with a timestamped `.bak` (src/bmconfigparser.py:120-140). File permissions are audited/fixed at key reload (src/shared.py:85, 196-218).
- `src/defaults.py` holds protocol PoW constants (`networkDefaultProofOfWorkNonceTrialsPerByte = 1000`, src/defaults.py:20-24) which `-t/--test` mode divides by 100 (src/bitmessagemain.py:163-168).

### 6. API server placement

`api.singleAPI` is just another `StoppableThread` started from `bitmessagemain` only when `apienabled` (src/bitmessagemain.py:213-219) and only if object processing is on. It builds a stdlib `SimpleXMLRPCServer` — or `jsonrpclib`'s `SimpleJSONRPCServer` when `apivariant=json` (src/api.py:215-226) — binding `apiinterface:apiport` (default 127.0.0.1:8442, src/default.ini:8-9) with port-collision retry into a random port (src/api.py:240-260), and registers a single `BMRPCDispatcher` instance (src/api.py:265, class at :469) whose `@command`-decorated methods form the RPC surface. Architecturally it is a *peer of the GUI*: it manipulates the same queues (`workerQueue`, `addressGeneratorQueue`) and helper functions (`helper_sent`, `helper_inbox`) rather than any private interface, and it waits on `sql_ready` before serving (src/api.py:236-238). Auth is HTTP Basic checked in `BMXMLRPCRequestHandler` (src/api.py:356); `defusedxml` is monkey-patched in if available, with a logged warning otherwise (src/api.py:98-103). Protocol details are covered by the dedicated API agent.

### 7. Data-flow narrative

**Send** (`msg`): UI/API validates the recipient with `addresses.decodeAddress`, inserts a row into `sent` with status `msgqueued` (`helper_sent.insert`, src/helper_sent.py:45) and puts `('sendmessage', toAddress)` on `workerQueue` (src/bitmessageqt/__init__.py:2289; src/api.py:1243). `singleWorker.sendMsg` (src/class_singleWorker.py:715) then, per queued row: if the recipient's pubkey isn't in `pubkeys`, it flips status to `doingpubkeypow`/`awaitingpubkey`, registers a decryption tag in `state.neededPubkeys`, and broadcasts a `getpubkey` object (requestPubKey, src/class_singleWorker.py:1406-1437) — the send resumes when `objectProcessor` sees the pubkey arrive and re-queues `sendmessage` (src/class_objectProcessor.py:1026). With the pubkey in hand: message is encoded (`helper_msgcoding.MsgEncode`, msgpack+zlib for the default "simple" encoding, src/helper_msgcoding.py:64, called at src/class_singleWorker.py:1197), an ack payload is generated, the plaintext (addr version, stream, behavior bitfield, sender pubkeys, dest ripe, message, ack) is signed and ECIES-encrypted to the recipient's encryption key (`highlevelcrypto.encrypt`, src/class_singleWorker.py:1232), wrapped in an object header (`embeddedTime`, type 2, version, stream — src/class_singleWorker.py:1252-1255), PoW'd (`_doPOWDefaults` → `proofofwork.run`, GPU→C ext→multiprocessing→pure-python fallback order, src/proofofwork.py:296-313), inserted into `state.Inventory[inventoryHash]` (src/class_singleWorker.py:1278) and announced via `invQueue.put((stream, hash))` (src/class_singleWorker.py:1304). `InvThread` fans the `inv` (or dandelion `dinv`) out to connected peers; `UploadThread` serves the payload on `getdata`. The `sent` row becomes `msgsent`; the ack round-trip (`checkackdata`, src/class_objectProcessor.py:74) later marks `ackreceived`, and `singleCleaner` re-queues anything unacked on a doubling schedule (src/class_singleCleaner.py:175-186).

**Receive**: a peer's `object` command arrives on a `TCPConnection` (dispatcher on the vendored asyncore, src/network/tcp.py:23); `BMNetworkThread` pumps sockets and enqueues the connection on `receiveDataQueue`; a `ReceiveQueueThread` runs `bmproto.bm_command_object` (src/network/bmproto.py:402), which checks PoW/expiry/duplication/stream (:420-439), stores the object in `state.Inventory` (:458-462), re-announces it to other peers via `invQueue` (:465) — this relay is what makes every node a mixer — and puts `(objectType, data)` on `objectProcessorQueue` (:443). `objectProcessor.processmsg` (src/class_objectProcessor.py:443) tries `shared.myECCryptorObjects` trial decryption against every own-address key; on success verifies the embedded ECDSA signature, inserts into `inbox` (`helper_inbox.insert`), signals the UI (`displayNewInboxMessage`, src/class_objectProcessor.py:677), and does PoW on the embedded ack object to send it back. `getpubkey` objects addressed to one of our identities cause the worker to publish our pubkey (src/class_objectProcessor.py:276-280).

### 8. Module dependency structure (bottom-up)

```
paths, defaults, version, singleton        (leaf)
   └─ bmconfigparser (default.ini + keys.dat)  ← everything below imports `config`
       └─ debug (logging; calls helper_startup.loadConfig() at import! debug.py:48)
pyelliptic (ctypes → libcrypto)  ← highlevelcrypto ← addresses/fallback
state, queues, helper_sql        (shared plumbing; no heavy deps)
protocol (wire format; imports highlevelcrypto, config, network.node — protocol.py:16-24)
storage/{storage,sqlite,filesystem} ← inventory (facade) → state.Inventory
network/: asyncore_pollchoose ← advanceddispatcher ← tls ← tcp/udp/proxy(socks4a,socks5)
          ← connectionpool ← networkthread; bmproto (parser) ; objectracker, dandelion,
          knownnodes, multiqueue; package-level queues in network/__init__.py
class_sqlThread / class_addressGenerator / class_singleWorker / class_objectProcessor /
class_singleCleaner / class_smtp*  (application threads; glued by threads.py + queues.py)
api.py, bitmessageqt/ (PyQt4), bitmessagecurses/, bitmessagekivy/   (frontends)
bitmessagemain.py (composition root), shutdown.py
```

The graph is wide but layered; the two chokepoints every module touches are `bmconfigparser.config` and `state`, so the SafeConfigParser fix unblocks nearly everything at once (CONFIRMED: `import bmconfigparser`, `import proofofwork` both die with the same AttributeError under 3.14.6).

### Py3.14 / OpenSSL 3.x findings (CONFIRMED vs SUSPECTED)

- **CONFIRMED (ran):** All 248 real `.py` files under `src/` parse cleanly under Python 3.14 AST (the 6 "failures" in `tests/mockbm/pybitmessage/*` are materialized git symlinks whose content is a relative path, e.g. `../../../addresses.py`). The straddle broke at *import/runtime*, not syntax.
- **CONFIRMED (ran):** `configparser.SafeConfigParser` AttributeError kills `bmconfigparser` and its whole dependency cone (src/bmconfigparser.py:18).
- **CONFIRMED (ran):** the vendored `network/asyncore_pollchoose.py` imports fine on 3.14 — the network stack does *not* depend on stdlib asyncore (all network modules import the vendored fork, e.g. src/network/networkthread.py:4, src/network/tcp.py:23).
- **CONFIRMED (read):** `class_smtpServer.py` imports stdlib `asyncore` **and** `smtpd` (src/class_smtpServer.py:4,10) — both removed in 3.12. Optional feature; quarantine or port it.
- **CONFIRMED (ran):** `threading.Thread.isAlive` no longer exists (removed 3.9) — `shutdown.doCleanShutdown` crashes at src/shutdown.py:26, also src/class_smtpServer.py:200. `threading.currentThread` (src/shutdown.py:58) still exists on 3.14, deprecation only.
- **CONFIRMED (ran):** The full crypto path works on Python 3.14.6 + OpenSSL 3.5.7 via the existing ctypes wrapper: `double_sha512`, `random_keys`, `makeCryptor`, ECIES `encrypt`→`decrypt` round-trip, and ECDSA `sign`/`verify` all succeed. The wrapper already branches on OpenSSL ≥ 1.1.0 (`EC_KEY_set_method` vs `ECDH_set_method`, src/pyelliptic/openssl.py:279-296). The EC_KEY_*/ECDH_compute_key API it binds (src/pyelliptic/openssl.py:150-176, 298) is *deprecated-but-present* in OpenSSL 3.x; risk is a future `no-deprecated` distro build or OpenSSL 4, not 3.5.7 (SUSPECTED, low urgency).
- **CONFIRMED (ran):** PoW math (`trial_value` on bytes input) executes correctly on py3, so the pure-python `_doSafePoW`/`_doFastPoW` fallback is viable once its callers pass bytes (src/proofofwork.py:98-125) — but `import proofofwork` currently fails only because of the bmconfigparser cascade (via `openclpow` → `config`, src/openclpow.py:9).
- **CONFIRMED (read):** py2 str/bytes mixing on the hot send path: `pack('>Q', …) + '\x00\x00\x00\x02'` — TypeError on py3 at src/class_singleWorker.py:1223, 1253 (msg), :267, :344, :419 (pubkey), :605 (broadcast), :1407 (getpubkey), and the legacy-ackdata fixup at :111. Every object *assembly* path needs a bytes-literal sweep; the receive path (`bmproto`) already coerces with `bytes(...)` (src/network/bmproto.py:443, 458-462).
- **CONFIRMED (read):** `distutils.version.StrictVersion` import at src/helper_startup.py:13 (used only in a Windows-XP check :287-290 — trivially removable); `platform.dist()` at setup.py:123 (removed py3.8).
- **CONFIRMED (read):** the Qt GUI is **PyQt4**, not PyQt5 (imports across src/bitmessageqt/*.py, e.g. src/bitmessageqt/uisignaler.py:2; dependency check demands PyQt4 at src/depends.py:384-391). PyQt4 has no Python-3.14-era builds; this is a port, not a fix.
- **SUSPECTED:** `storage/storage.py` still prefers `collections.MutableMapping` with a py3 fallback (src/storage/storage.py:7-10 — works, but the try order is backwards); `sqlThread`'s `conn.text_factory = str` (src/class_sqlThread.py:48) changes blob/text semantics between py2 and py3 — expect latent bytes-vs-str issues in every sqlQuery consumer (e.g. `str(payload)` at src/storage/sqlite.py:98).

### Top risks / action items

1. **[Blocker] `bmconfigparser` SafeConfigParser subclassing** (src/bmconfigparser.py:18, plus `readfp` alias :177) — single fix that unblocks the entire import graph; do it first and re-run an import sweep.
2. **[Blocker] str/bytes on object assembly** — all `pack(...) + '\x00...'` sites in class_singleWorker.py (and audit `protocol.py`, `addresses.py` similarly); wrong fixes here produce silently-invalid wire objects, so build golden-payload tests against `src/tests` fixtures before touching.
3. **[Blocker] GUI is PyQt4** — decide: port `bitmessageqt` to PyQt5/6 (4.3k lines in `__init__.py` alone plus `uic` runtime loading, src/bitmessageqt/widgets.py:1) or ship daemon+API/curses first and stage the GUI port.
4. **[High] shutdown path** — `isAlive` (src/shutdown.py:26) breaks every clean exit, which in turn breaks inventory flush and objectprocessorqueue persistence; fix alongside a full shutdown-sequence test.
5. **[High] sqlite text_factory/blob semantics** (src/class_sqlThread.py:48) — audit all `sqlQuery` consumers for bytes/str expectations; msgid/ackdata/hashes are blobs.
6. **[Medium] stdlib `smtpd`/`asyncore` in class_smtpServer.py** — gate behind import guard or drop; only reachable in daemon mode with `smtpd=true`.
7. **[Medium] PoW performance** — no compiled `bitmsghash.so`; pure-python fallback works but is orders of magnitude slower; build the C extension (`proofofwork.buildCPoW`, src/proofofwork.py:265-291) as part of packaging.
8. **[Low] OpenSSL 3.x** — currently fully functional (verified round-trip); track the deprecated EC_KEY/ECDH API for eventual EVP migration; also remove `distutils`/`platform.dist()` remnants (src/helper_startup.py:13, setup.py:123) and the py2-only `src/pybitmessage` launcher.
