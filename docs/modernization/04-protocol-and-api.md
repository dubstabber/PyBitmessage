# Protocol & Message Handling

> Wire primitives, object processing, message codecs, the message-type system, and the RPC/API surface.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Protocol & Message-Handling Layer

This section covers the Bitmessage wire protocol, inbound-object processing, the msgpack message-payload codec, the extensible message-type registry, the XML-/JSON-RPC API, the SMTP gateway and CLI, and cross-cutting serialization / Python-2→3 hazards. Line citations are `file:line`. Findings are tagged **CONFIRMED** (observed by running code / exact source) or **SUSPECTED** (evident from source but not executed end-to-end because the module cannot import).

### 1. `src/protocol.py` — wire-protocol primitives

The module defines the low-level packet grammar and object introspection helpers. It never touches sockets itself; the network threads call into it.

**Constants & structs**
- Magic numbers `MAGIC_MAINNET=0xE9BEB4D9` / `MAGIC_TESTNET=0xFB110907` (`protocol.py:28-29`), selected at runtime by `get_magic()` reading `config.safeGetBoolean('bootstrap','testnet')` (`protocol.py:32-36`).
- Size/count guards: `MAX_MESSAGE_SIZE=1600100` (~1.6 MB inv), `MAX_OBJECT_PAYLOAD_SIZE=2**18` (256 kB), `MAX_OBJECT_COUNT=50000`, `MAX_TIME_OFFSET=3600` (`protocol.py:43-50`). These are the DoS ceilings enforced later in `network/bmproto.py:414`.
- Service/bitfield flags (`NODE_NETWORK=1`, `NODE_SSL=2`, `NODE_DANDELION=8`, `BITFIELD_DOESACK=1`) at `protocol.py:53-67`.
- Object-type discriminants: `OBJECT_GETPUBKEY=0`, `OBJECT_PUBKEY=1`, `OBJECT_MSG=2`, `OBJECT_BROADCAST=3`, plus `OBJECT_ONIONPEER/I2P/ADDR` (`protocol.py:75-81`). These integers are the dispatch keys in `class_objectProcessor.run` (`class_objectProcessor.py:77-85`).
- `Header = Struct('!L12sL4s')` (`protocol.py:88`): 4-byte magic, 12-byte command, 4-byte length, 4-byte checksum. `VersionPacket = Struct('>LqQ20s4s36sH')` (`protocol.py:90`).

**Header / checksum construction** — `CreatePacket(command, payload)` (`protocol.py:316-324`) computes the checksum as the first 4 bytes of `sha512(payload)` and `Header.pack_into`s a `bytearray`. This is the canonical framing; the docstring notes new code should prefer it over `Header.pack`.

**varint** — protocol.py delegates varint work to `addresses.encodeVarint/decodeVarint` (imported `protocol.py:19`); `addresses` imports cleanly under 3.14 (**CONFIRMED**). `decodeObjectParameters` (`protocol.py:449-457`) parses `expiresTime`, `objectType`, and `toStreamNumber` from a raw object with a `>Q`/`>I` + varint layout — this is the minimum needed to seat an object in inventory and is reused by the API's dissemination commands.

**PoW validation** — `isProofOfWorkSufficient` (`protocol.py:283-310`) recomputes the target from TTL, length, and the `double_sha512` of the object, using `defaults.networkDefault*`. Note the target arithmetic uses `/` (true division in py3) producing floats; comparison `POW <= 2**64/(...)` still works but changes rounding vs. py2 floor division — **SUSPECTED** subtle acceptance-boundary drift, low impact.

**Address / stream helpers** — `encodeHost` (`protocol.py:127-135`) handles onion (`\xfd\x87\xd8\x7e\xeb\x43` + b32), IPv4-mapped, and IPv6; `checkIPAddress`/`checkIPv4Address`/`checkIPv6Address` (`protocol.py:175-252`) filter loopback/private/local ranges and are byte-oriented (`host[0:1]==b'\x7F'`, etc.) — already py3-correct. `checkIPv6Address` still has a py2 `ord()` path guarded by `try/except TypeError` (`protocol.py:240-242`), harmless under py3.

**Version/addr assembly** — `assembleVersionMessage` (`protocol.py:349-429`) and `assembleAddrMessage` (`protocol.py:327-346`) build byte payloads with `struct.pack` and `encodeVarint`; both operate on `b''` accumulators and are byte-clean. `assembleErrorMessage(...)` (`protocol.py:432-443`) has **SUSPECTED** bug: defaults `inventoryVector=''`/`errorText=''` are `str`, and `payload += inventoryVector` mixes `bytes += str` → `TypeError` if called with the defaults under py3 (callers currently pass bytes).

**`CheckAndShareObjectWithPeers`** — This function no longer exists under that name. The only textual trace is a stale comment (`class_objectProcessor.py:1053`, "shared.checkAndShareObjectWithPeers function will verify"). The check-and-share pipeline has migrated into the network layer: `network/bmproto.py:bm_command_object` (`bmproto.py:402-468`) performs the size guard (`:414`), `checkProofOfWorkSufficient / checkEOLSanity / checkAlreadyHave / checkStream / checkObjectByType` (`:421-442`), then hands validated objects to `objectProcessorQueue` (`:443`), writes them to `state.Inventory` (`:458`), and re-advertises via `invQueue.put(...)` (`:465`). Sharing to peers is finished by `network/invthread.py`. **Design-doc note:** any maintainer looking for the old monolithic function should be pointed here.

**Import status — CONFIRMED BROKEN.** `python3 -c "import protocol"` fails:
```
protocol.py:21  from bmconfigparser import config
  → bmconfigparser.py:18  SafeConfigParser = configparser.SafeConfigParser
    AttributeError: module 'configparser' has no attribute 'SafeConfigParser'
```
The import chain is: `protocol.py:21` → `bmconfigparser` → `from six.moves import configparser` (`bmconfigparser.py:11`) which maps to stdlib `configparser` (**CONFIRMED**: `six.moves.configparser.__name__ == 'configparser'`), whose `SafeConfigParser` alias was **removed in Python 3.12** (**CONFIRMED**: `'SafeConfigParser' in dir(configparser)` → `False`). Nothing in protocol.py itself is the problem — it is purely transitive through the config singleton.

**Minimal fix.** In `bmconfigparser.py:18`, `SafeConfigParser` and `ConfigParser` are behaviorally identical since Python 3.2 (the "safe" interpolation became the default and the old unsafe one was renamed `LegacyInterpolation`). Replace:
```python
SafeConfigParser = configparser.SafeConfigParser   # bmconfigparser.py:18
```
with `SafeConfigParser = configparser.ConfigParser`. That single line unblocks `protocol`, `helper_msgcoding`, `inventory`, `network.bmproto`, and most of the app. Secondary check: the `readfp` fallback at `bmconfigparser.py:176-177` (`BMConfigParser.read_file = BMConfigParser.readfp`) is **safe** — `read_file` exists on py3 `ConfigParser`, so `getattr(..., 'read_file', False)` is truthy and the removed `readfp` is never dereferenced (**CONFIRMED**: `hasattr(RawConfigParser,'readfp')` → `False`, but the guard prevents the access).

### 2. `src/class_objectProcessor.py` — inbound object validation / decryption / dispatch

Single `objectProcessor` thread (`:41`) draining `queues.objectProcessorQueue`. `run()` (`:69-132`) pops `(objectType, data)`, calls `checkackdata` (ACK matching, `:134-163`), then dispatches on the `protocol.OBJECT_*` integer (`:77-100`). Notable behaviors:

- **getpubkey** (`:185-280`): length sanity (`>200` rejected), varint address-version + stream parse, matches `shared.myAddressesByHash`/`myAddressesByTag`, rate-limits pubkey re-send to 28 days (`:266`), and enqueues the worker POW jobs.
- **pubkey** (`:282-441`): version 2/3 stored after `highlevelcrypto.to_ripe`; v3 additionally ECDSA-verified (`:378`); v4 decrypted via `protocol.decryptAndCheckPubkeyPayload` (`:431`) keyed by a 32-byte tag looked up in `state.neededPubkeys` (`:425`).
- **msg** (`:443-757`): tries every private key in randomized order to defeat timing attacks (`:467-485`), verifies the Surreptitious-Forwarding guard `toRipe == embedded destination_ripe` (`:539`), ECDSA-verifies the signed span (`:574`), enforces the recipient's higher PoW demand for v3+ non-chan addresses (`:620-634`), applies black/white-list (`:639-655`), decodes via `helper_msgcoding.MsgDecode` (`:659`), inserts into inbox, optionally fires `apinotifypath` (`:688`) and re-broadcasts for mailing lists (`:692-725`). ACK is only emitted if `ackDataHasAValidHeader` passes (`:729-741`).
- **broadcast** (`:759-982`): v4 (trial-decrypt against subscription cryptors) and v5 (tag lookup, `:817-834`); tag recomputed as `double_sha512(varint(ver)+varint(stream)+ripe)[32:]` and matched (`:899-908`); signature verified (`:926`).

**Python-2→3 defects in this module (CONFIRMED by inspection; module cannot run because `data` is wire `bytes`):**

- `ackDataHasAValidHeader` (`:1060-1061`): `command = command.rstrip('\x00')` then `command != 'object'`. `Header.unpack` yields the 12-byte command field as **bytes**; `bytes.rstrip('\x00')` raises `TypeError: a bytes-like object is required, not 'str'` (**CONFIRMED** via isolated repro). Even if it didn't raise, `bytes(...) != 'object'` (str) is always `True`, so no ACK would ever validate. This silently kills acknowledgement of every received message.
- Pervasive `str`+`bytes` key concatenation: `pubSigningKey = '\x04' + data[...]` / `pubEncryptionKey = '\x04' + data[...]` at `:310, :315, :361, :363, :519, :521, :867, :870`. `'\x04'` is a `str` literal; the slice is `bytes`; `str + bytes` raises `TypeError: can only concatenate str (not "bytes") to str` (**CONFIRMED** via repro). This breaks pubkey/msg/broadcast processing at the point of key reconstruction on py3. Every object-processing path is affected.
- These two classes of bug prove the module has never executed under py3; they must be fixed (prefix with `b'\x04'` and compare/`rstrip` against `b'object'`/`b'\x00'`) as part of the port.

`decryptAndCheckPubkeyPayload` in protocol.py has the same `'\x04' + decryptedData[...]` pattern (`protocol.py:526, :528`) — **CONFIRMED** same defect.

### 3. `src/helper_msgcoding.py` — msgpack codec, payload format, DoS guards

Encodings: `IGNORE=0, TRIVIAL=1, SIMPLE=2, EXTENDED=3` (`:21-24`). `MsgEncode` (`:44-81`) picks a handler by encoding; `MsgDecode` (`:84-161`) reverses it.

- **SIMPLE (type 2, the common path)**: encode builds `'Subject:%(subject)s\nBody:%(body)s' % message` (`:75`). Decode `decodeSimple` (`:145-161`) uses **`string.find(data, '\nBody:')`** (`:147`) — the module-level `string.find` function was **removed in Python 3** (**CONFIRMED**: `hasattr(string,'find')` → `False`). Any simple-encoded inbound message therefore raises `AttributeError` inside `MsgDecode`, which `processmsg` catches only as `MsgDecodeException` (`:661`) — the `AttributeError` escapes to the generic critical-error handler in `run()` (`:111`), so the message is dropped. This is a **high-impact CONFIRMED** py2→3 bug on the primary decode path. Fix: `data.find('\nBody:')` (and ensure `data` is `str`, since decode is fed decrypted `bytes`).
- **EXTENDED (type 3)**: `encodeExtended` (`:60-71`) does `zlib.compress(msgpack.dumps(msgObj.encode(message)), 9)`; `decodeExtended` (`:100-143`) streams `zlib.decompressobj().decompress(...)` in bounded chunks capped at `config.safeGetInt("zlib","maxsize")` and raises `DecompressionSizeException` if exceeded (`:104-118`). This is the **zip-bomb guard** and is well-formed. `DecompressionSizeException` carries `.size` (`:37-41`) and is surfaced by `objectProcessor.run` (`:101-106`). One py3 wrinkle: the loop compares `got == ""` (str) but `dc.decompress` returns `bytes` (**SUSPECTED**: `got` will be `b''`, never equal to `""`, so the intended EOF `break` at `:110` never fires; the loop instead relies on running out of `unconsumed_tail` — usually terminates but the EOF fast-path is dead).
- msgpack exception handling references `msgpack.exceptions.PackException/UnpackException/ExtraData` (`:68, :123-124`) — **CONFIRMED** present in installed msgpack 1.1.2.

**Import status — CONFIRMED BROKEN**, same root cause: `helper_msgcoding.py:9 from bmconfigparser import config` → `SafeConfigParser` AttributeError. Also transitively imports `messagetypes` (`:8`). Fixed by the one-line bmconfigparser change.

**msgpack fallback chain** (`:13-19`): `import msgpack` → else `import umsgpack` → else `import fallback.umsgpack.umsgpack`. On this host `msgpack` 1.1.2 is installed so the fallback is dormant (**CONFIRMED**). Latent hazard: the vendored `fallback/umsgpack/umsgpack.py` does **not** expose a `msgpack.exceptions.PackException` namespace, so if the code ever fell back, `:68`/`:123` would `AttributeError`. Not a live issue today.

### 4. `src/messagetypes/` — extensible message-type system

- `__init__.py:constructObject(data)` (`:8-32`): dispatches on the msgpack `""` key against a `whitelist = ["message"]` (`:10`) — **note `vote` is intentionally not whitelisted**, so votes are parsed as modules but rejected at construction. Uses `import_module(".{}".format(data[""]), __name__)` + `getattr(..., data[""].title())` (`:14`) to resolve the class dynamically. The dynamic import is constrained by the whitelist, so it is **not** an arbitrary-import gadget. At load time it auto-discovers type modules by scanning the package directory (`:43-55`) unless frozen (`:40-41`), in which case it statically imports `message, vote`.
- `message.py`: `MsgBase.__init__` sets `self.data = {"": <classname lower>}` (`:9`). `Message.decode` (`:16-32`) UTF-8-decodes `subject`/`body` with `errors='replace'`, catching bare `except:` — py3-safe (values arrive as `bytes` from msgpack and `.decode('utf-8','replace')` works). `encode` (`:34-40`) round-trips the dict.
- `vote.py`: `Vote(MsgBase)` (`:8-30`) with `decode`/`encode`/`process`; reachable only if `"vote"` is added to the whitelist.

This registry is the clean, forward-looking part of the layer. It imports fine in isolation except that `helper_msgcoding` (its consumer) is blocked upstream. **SUSPECTED** portability nit: the directory scan `import_module` at `:51` will happily import any `*.py` dropped in the folder at process start — acceptable since it is a code directory, but worth a comment for maintainers.

### 5. `src/api.py` — XML-RPC / JSON-RPC surface

**Transport & variant selection.** `singleAPI.run` (`:203-279`) instantiates `xmlrpc_server.SimpleXMLRPCServer` (`six.moves.xmlrpc_server` → stdlib `xmlrpc.server`, **CONFIRMED** present) unless `apivariant=='json'`, in which case it tries `jsonrpclib.SimpleJSONRPCServer.SimpleJSONRPCServer` (`:220-221`). **CONFIRMED** `jsonrpclib` is **not installed** here, so JSON mode silently downgrades to XML-RPC with a warning (`:223`). `apivariant=='legacy'` wraps every result in `json.dumps` (`:328-340`). The dispatcher `BMRPCDispatcher` is built by the `CommandHandler` metaclass (`:282-306`), which reads `apivariant` **once at class-definition (import) time** (`:293`) — so switching variant requires a process restart (design limitation, worth documenting).

**Exposed methods** (all via `@command(...)` aliases, `:591`-`:1610`): address decode/list/create (random, deterministic, chan, join/leave), address-book and black/white-list CRUD, inbox/sent enumeration and by-id/by-ackdata/by-receiver getters, trash, `sendMessage`/`sendBroadcast`, `getStatus`, subscriptions, `disseminatePreEncryptedMsg`/`disseminatePubkey` (inject raw objects + PoW into the network), `getMessageDataByDestinationHash`, `clientStatus`, `listConnections`, `statusBar`, `deleteAndVacuum`, `shutdown`, plus test stubs (`helloWorld`, `add`) and a `@testmode` `undeleteMessage`.

**Auth model.** HTTP Basic only. `BMXMLRPCRequestHandler.do_POST` (`:360-441`) reads the body, then `APIAuthenticateClient` (`:443-464`): base64-decodes the `Authorization` header and compares `emailid == config.get(apiusername) and password == config.get(apipassword)` (`:453-457`). Security concerns for the security agent:

- **Non-constant-time credential comparison** (`:453-457`): plain `==` on username and password → timing oracle. Should use `hmac.compare_digest`. **CONFIRMED** in source.
- **Credentials in plaintext config** and Basic auth over **cleartext HTTP** (no TLS in this server). Mitigated only by default bind to `127.0.0.1` (`apiinterface`, `:23`). If an operator sets `apiinterface=0.0.0.0`, credentials and all message content are exposed.
- **Password containing `:`** breaks `...decode('utf-8').split(':')` (`:451-452`) → `ValueError` → caught by `do_POST`'s broad `except` → HTTP 500 rather than 401 (**SUSPECTED**, minor).
- **2-second sleep on auth failure** (`:400, :462`) is a crude anti-bruteforce but also a self-DoS lever (each bad request pins the single-threaded handler for 2 s; the server is `handle_request` one-at-a-time, `:234-238`).

**XML-parsing safety.** `from defusedxml.xmlrpc import monkey_patch` is applied at import if available (`:98-104`). **CONFIRMED** `defusedxml` **is installed** here and `monkey_patch` imports cleanly, so XML entity-expansion / billion-laughs / external-entity attacks against the XML-RPC unmarshaller are mitigated **when defusedxml is present**. If it is ever absent, the code only logs a warning and proceeds with the **vulnerable stdlib `xmlrpc`** parser (`:100-102`) — flag for the security agent: this should arguably be fatal, not a warning, on a network-exposed interface.

**Injection review.** SQL is uniformly parameterized (`sqlQuery/sqlExecute` with `?`), including all inbox/sent/subscription/addressbook queries — **no SQL injection found** in user-supplied values. The black/white-list helpers interpolate the *table-name kind* via `%slist` string formatting (`:559, :573-580, :586`), but `kind` is always an internal literal `'black'`/`'white'` and `setBlackWhitelistKind` validates against a fixed tuple (`:680-685`), so this is **not** an injection vector. `subprocess.call([apiNotifyPath, ...])` (`:271`) and in the object processor (`:688, :977`) execute a config-controlled path with a fixed argv (list form, no shell) — local-config trust only.

**Python-2→3 defects in api.py (CONFIRMED):**
- `func.func_code.co_argcount` / `func.func_defaults` (`:1625, :1631`) are **py2 function attributes** (py3: `__code__` / `__defaults__`). This lives in the wrong-arg-count error branch of `_handle_request` (`:1620-1636`); under py3 it raises `AttributeError`, which `_dispatch` catches (`:1651`) and reports as generic APIError 21 — so the friendly "takes at most N parameters" message is dead and error reporting is degraded.
- **bytes-vs-str return contract**: `_dump_inbox_message`/`_dump_sent_message` return `hexlify(msgid)` and `base64.b64encode(subject)` (`:528-535, :545-553`), both of which yield **`bytes`** on py3. Marshalled through XML-RPC these become `<base64>` binary blobs instead of the ASCII hex/base64 **strings** that all existing API clients expect — a silent API-contract break. Same for `HandleDecodeAddress`'s `base64.b64encode(ripe)` (`:517`) and the many `hexlify(...)` returns (`:1018, :1089, :1245, :1286, :1425`). **SUSPECTED→CONFIRMED-by-type** (needs `.decode('ascii')` wrapping during the port).

**Import status — CONFIRMED BROKEN** via `bmconfigparser` (`api.py:87`).

### 6. `bitmessagecli.py` and the SMTP gateway

**`bitmessagecli.py`** — Shebang still `#!/usr/bin/python2.7` (`:1`). Protocol-wise it is a thin XML-RPC client: `xmlrpclib.ServerProxy(apiData())` (`:1864`) over `six.moves.xmlrpc_client`, with `raw_input` shimmed via `six.moves.input` (`:23`). **CONFIRMED import-broken twice**: `import imghdr` (`:17`) — `imghdr` was **removed in Python 3.13** (`ModuleNotFoundError`, **CONFIRMED**) — and `from bmconfigparser import config` (`:26`) — the SafeConfigParser cascade. Both must be addressed; `imghdr` appears to be a vestigial import (attachment sniffing) and can likely just be dropped.

**`class_smtpServer.py`** — **CONFIRMED import-broken and not one-line fixable.** It does `import asyncore` (`:4`) and `import smtpd` (`:10`); **both modules were removed in Python 3.12** (`ModuleNotFoundError` for `asyncore`, `asynchat`, and `smtpd`, all **CONFIRMED**). Unlike the network stack — which uses the **vendored** `network/asyncore_pollchoose.py` (imported as `from . import asyncore_pollchoose as asyncore` across `network/tcp.py`, `proxy.py`, etc.) and is self-contained (its only `asynchat` reference is a docstring at `asyncore_pollchoose.py:859`, no real import, **CONFIRMED**) — the SMTP server depends on **stdlib** `asyncore` **and** `smtpd`. `smtpd` has no vendored replacement in this tree, so the SMTP gateway is dead on 3.12+. Migration requires a rewrite onto `aiosmtpd` (the sanctioned `smtpd` successor) or an equivalent. Protocol details worth preserving during that rewrite: custom `EHLO`/`AUTH PLAIN` handling (`:38-64`), `AUTH`-gated `DATA` (`:66-71`), envelope/domain validation against `bmaddr.lan` and local `config.addresses()` (`:136-153`), and `text/plain` body extraction (`:160-164`). Also `thread.isAlive()` (`:200`) is a py2 method name (py3: `is_alive`) — **CONFIRMED** latent bug in the signal handler.

**`class_smtpDeliver.py`** — Outbound SMTP client thread; imports are py3-clean (`smtplib`, `six.moves.email_mime_text` — **CONFIRMED** importable, `six.moves.urllib.parse`), but it still imports `bmconfigparser` (`:15`) so it inherits the SafeConfigParser break. Protocol logic (`:51-81`) parses a `smtpdeliver` URL, opens `smtplib.SMTP`, `starttls()`, and `sendmail`. Two **CONFIRMED** py2→3 bugs: `toLabel = map(...)` (`:63-67`) returns a lazy iterator on py3, so `if toLabel:` (`:68`) is always truthy and `toLabel[0]` (`:69`) raises `TypeError` (iterators aren't subscriptable) — the whole block is wrapped in a bare `except` (`:80`) so delivery silently fails and logs an error.

### 7. Serialization safety

- **msgpack**: only used for EXTENDED (type 3) message bodies (`helper_msgcoding.py`), decoded under the zlib-size guard and the `messagetypes` whitelist — a reasonable containment story. Installed `msgpack` 1.1.2 is used; the vendored `fallback/umsgpack/umsgpack.py` (u-msgpack-python v2.4.1) is version-aware (defines `xrange=range` for py3 at `:997`) and dormant here.
- **pickle**: **No `pickle`/`cPickle` usage** in any of the protocol/message/API/SMTP modules reviewed. (Good — no untrusted-deserialization gadget on the wire path.)
- **XML**: only in the XML-RPC server path, mitigated by `defusedxml` monkey-patch when present (§5). No other XML parsing in this layer.
- **JSON**: `json` in api.py is stdlib and safe; JSON-RPC server (`jsonrpclib`) is optional and absent here.
- **eval/exec**: none in these modules. Dynamic dispatch is via `import_module` bounded by an explicit whitelist (`messagetypes/__init__.py:10`) and `getattr` on the config validator factory (`bmconfigparser.py:142-147`) — both constrained.

### 8. Python-2→3 wire/encoding issues (consolidated, all CONFIRMED unless noted)

| Location | Issue | Effect |
|---|---|---|
| `bmconfigparser.py:18` | `configparser.SafeConfigParser` removed (3.12) | Blocks import of protocol, helper_msgcoding, api, inventory, network.bmproto |
| `helper_msgcoding.py:147` | `string.find(...)` removed in py3 | SIMPLE (type-2) inbound messages fail to decode |
| `class_objectProcessor.py:1060` | `bytes.rstrip('\x00')` | TypeError → ACK validation always fails |
| `class_objectProcessor.py:310,315,361,363,519,521,867,870` + `protocol.py:526,528` | `'\x04' + <bytes slice>` | TypeError → pubkey/msg/broadcast decode broken |
| `helper_msgcoding.py:110` | `got == ""` vs `bytes` | Dead EOF fast-path (SUSPECTED) |
| `protocol.py:437-442` | `bytes += str` on default args | `assembleErrorMessage()` TypeError with defaults (SUSPECTED) |
| `api.py:1625,1631` | `func_code`/`func_defaults` | Arg-count error message is dead code |
| `api.py:517,528-535,545-553,1018,...` | `hexlify`/`b64encode` return bytes | XML-RPC returns binary instead of ASCII string (API-contract break) |
| `bitmessagecli.py:17` | `import imghdr` removed (3.13) | CLI import fails |
| `class_smtpServer.py:4,10` | `asyncore`/`smtpd` removed (3.12) | SMTP server import fails; needs rewrite |
| `class_smtpServer.py:200` | `thread.isAlive()` | AttributeError in signal handler |
| `class_smtpDeliver.py:63-69` | `map(...)` non-subscriptable | SMTP delivery label path fails silently |

`struct` usage throughout is byte-clean (operates on `b''` accumulators and `bytearray`); `base64`/`hexlify`/`unhexlify` are the main byte↔str seams (§5). No `StringIO`-vs-`BytesIO` misuse was found in these modules (the API body reader correctly accumulates `bytes` and `b''.join`s, `api.py:384-392`).

### Top risks / action items (ranked by severity)

1. **`SafeConfigParser` cascade (blocker).** One-line fix `SafeConfigParser = configparser.ConfigParser` at `bmconfigparser.py:18` unblocks the entire protocol/message/API/inventory/network import graph. Do this first; nothing else in this layer can be tested until it lands. **CONFIRMED.**
2. **Object-processing bytes/str breakage.** `'\x04' + bytes` (8+ sites in `class_objectProcessor.py`, 2 in `protocol.py`) and `bytes.rstrip('\x00')` (`:1060`) break every pubkey/msg/broadcast path and all ACK handling on py3. Must be ported (use `b'\x04'`, compare against `b'object'`/`b'\x00'`). **CONFIRMED.**
3. **`string.find` in the SIMPLE decoder** (`helper_msgcoding.py:147`) silently drops the most common message type. Trivial fix (`data.find(...)`), high user-visible impact. **CONFIRMED.**
4. **SMTP server is unshippable on 3.12+** — depends on removed stdlib `asyncore`+`smtpd` with no vendored replacement (unlike the network stack). Requires a real port to `aiosmtpd`. `class_smtpServer.py:4,10`. **CONFIRMED.**
5. **API security (for the security agent):** non-constant-time credential compare (`api.py:453-457`; use `hmac.compare_digest`); XML-RPC falls back to the **unsafe stdlib parser** with only a warning if `defusedxml` is missing (`api.py:100-104`) — make it fatal on a network-facing bind; Basic auth over cleartext HTTP is only safe because of the `127.0.0.1` default. Authenticated `disseminate*` methods let a client inject arbitrary objects/PoW into the network by design. **CONFIRMED** (defusedxml currently present, mitigating the parser risk).
6. **API bytes-return contract break.** `hexlify`/`b64encode` now return `bytes`; XML-RPC will emit `<base64>` blobs instead of hex/base64 strings, breaking existing clients. Wrap returns in `.decode('ascii')` during the port. **CONFIRMED-by-type.**
7. **CLI (`bitmessagecli.py`) import** fails on removed `imghdr` (3.13) plus the SafeConfigParser cascade; `imghdr` is vestigial and can be deleted. **CONFIRMED.**
8. **Lower-severity py2 remnants:** `assembleErrorMessage` default-arg `bytes+=str` (`protocol.py:437`), dead EOF branch in `decodeExtended` (`helper_msgcoding.py:110`), `thread.isAlive` and `map()[0]` in the SMTP threads, and the import-time (restart-required) `apivariant` capture in the API metaclass. **SUSPECTED/CONFIRMED as noted.**

Positive notes for the maintainer: SQL is uniformly parameterized (no injection), no `pickle` on the wire path, the msgpack path is contained by a size guard + type whitelist, the zip-bomb guard in `decodeExtended` is sound, and the vendored `network/asyncore_pollchoose.py` already insulates the core network stack from the `asyncore` removal — only the SMTP gateway still depends on stdlib async modules.
