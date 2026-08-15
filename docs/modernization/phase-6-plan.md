# Phase 6 — Survive a hostile peer, a hostile disk, and a supervisor

> Written in the style of [PLAN.md](PLAN.md), to be merged into it when Phase 6
> lands. Every item below was verified against `main` at `beffc57` (clean tree)
> by reading the current source — **not** against the 2026-08-12 security
> analysis, several of whose findings (S1 pickle, S2 the committed private key,
> S3 UPnP XML, S4 the `ssl.wrap_socket` branch, S7 the pycrypto fallback) have
> already been fixed and were re-checked before anything here was written.
>
> Baseline suite measured today: **509 passed, 4 skipped** (513 collected).
> `PLAN.md:93` and `AGENTS.md:37` still say 504; correct that when the first
> item lands.
>
> Produced by a 35-agent audit: six lens-specific finders over the tree, then
> two independent adversarial skeptics per finding on different lenses
> (*reachability* and *already-fixed*), each instructed to refute. 33 raw
> findings, 14 verified. No finding survived unchanged — the skeptics corrected
> severity or reachability on most of them, and the corrected versions are what
> appear below.

## What Phase 6 is

Phases 0–5 made the node *correct*: byte-identical on the wire,
consensus-identical PoW, a GUI that runs, a build that locks. Phase 6 makes it
*survivable*. Every finding below is the same shape — the node does the right
thing on the happy path and dies quietly on the unhappy one, with no log line,
no non-zero exit, and no recovery. Three are reachable by any stranger on the
internet; one destroys private keys; one has already shipped a container whose
only control interface never binds.

This is not a port-regression hunt. It is the class of bug the port made
*visible* (`-t` now runs to completion, so its `cleanup()` is live; the GUI now
imports, so `settings.py` is reachable) plus the upstream debt that a headless
daemon on a modern supervisor can no longer carry.

## The single highest-value item: 6.1

**Bound the wire parser's array counts.** It is the only item here that a
stranger can trigger with no authentication, no proof-of-work, no completed
handshake, and a single ~130-byte packet — and the result is that every
`ReceiveQueue` worker (default 3) is pinned forever while RSS climbs to the OOM
killer. It costs one commit and ~15 lines in one function. Nothing else
combines "anyone on the internet" with "one commit". Do it first.

Next cheapest-highest: **6.2** and **6.3**, both ~10 lines. 6.2 in particular is
what turns 6.6–6.10 from archaeology into debugging.

## Consensus-critical items — freeze golden vectors BEFORE touching code

Only two items go near the wire, and neither *produces* bytes. They are
**acceptance-critical**, which is the same hazard wearing different clothes: a
bound that is too tight silently stops accepting legitimate traffic, and a node
that stops accepting `addr`/`inv` stops syncing without ever logging an error.
That is exactly the silent divergence this project rates above a crash.

- **6.1 — `decode_payload_content`.** Freeze golden frames first: a
  maximum-legal `addr` (`MAX_ADDR_COUNT = 1000`, `protocol.py:40`, pattern
  `LQIQ16sH`), a large legal `inv` (`l32s`), a multi-stream `version`
  (`IQQiiQlslv`), a long `error` (`vvlsls`), and `getdata`. Assert the decoder
  returns identical Python structures before and after.
- **6.4 — `processonion`.** Freeze a valid onionpeer object (v3 service id,
  port 8444) and assert it still lands in `knownNodes` unchanged.

Everything else (6.2, 6.3, 6.5–6.12) touches no wire byte and no PoW input. Say
so in the commit messages so a reviewer does not have to re-derive it.

---

## 6.1 Bound the wire parser's array counts

**What.** `src/network/bmproto.py:276-277` reads an array count straight out of
`decode_payload_varint()` into `size` — a value an attacker chooses freely in
`0 .. 2**64-1` — then loops `size` times appending to a Python list. There is no
upper bound. The guard that looks like it handles this,
`if self.payloadOffset > self.payloadLength: raise BMProtoInsufficientDataError()`
at `:340-344`, is **unreachable dead code**: the `while True:` at `:266` has
exactly one exit, `return parserStack[depth][5]` at `:335`, so control never
falls past the loop.

Fixed-width tokens (`H`/`I`/`Q`) raise `struct.error` on a short payload and are
caught. `v` (varint) and `s` (string) never raise — `decodeVarint` on an
exhausted buffer returns `(0, 0)` and a slice past the end returns `b''` — so
the loop just counts down and appends.

Reachable **before the handshake completes**: `state_bm_command` (`:142-146`)
explicitly allows `error`, `version` and `verack` when `not
self.fullyEstablished`. `bm_command_version` (`:577`) decodes `IQQiiQlslv`,
whose trailing `lv` is a varint-counted array of stream varints. The only gate
is the SHA-512 checksum, which the attacker computes over their own payload.
`bm_command_error` (`:350`, pattern `vvlsls`) is the same shape.

Reproduced by both skeptics: pattern `lv` with count `2**64-1` grew RSS
50 MB → 120 MB in 6 s and climbing; pattern `l32s` spun `payloadOffset` past
105 M with the thread never returning. `_command_inv`'s `len(items) >
MAX_OBJECT_COUNT` check (`:388`) is *after* `decode_payload_content` returns —
which it never does.

**Corrections from review.** Severity is **high**, not critical: this is
availability-only (CPU/OOM), not RCE and not a consensus divergence, and this
project deliberately weights DoS below wire correctness. The `inv`/`getdata`/
`addr` variants require an established connection (the pre-handshake allowlist
blocks them), so the *unauthenticated* vector is specifically `version` and
`error`.

**Why it matters here.** `decode()` runs synchronously on `ReceiveQueueThread`
workers (`receivequeuethread.py:45`), pool size `threads/receive`, default 3.
Three hostile `version` frames starve all network processing; the connection
never calls `task_done`, so the worker is gone for the life of the process. The
node stays alive and listening, so a supervisor sees nothing wrong.

**Fix shape.** The moment `size` is read, clamp it against the bytes actually
remaining: `size > self.payloadLength - self.payloadOffset` is *always* invalid,
because every token that can appear in an array consumes at least one byte —
`v` ≥ 1, `i`/`H`/`I`/`Q` fixed ≥ 1, `Ns` exactly N ≥ 1, and for `ls`/`Ls` the
count *is* a byte length. All seven live patterns were checked (`Q16sH`,
`vvlsls`, `l32s` ×2, `QQIvv`, `LQIQ16sH`, `IQQiiQlslv`); none can encode a
zero-width element. `payloadLength` is already capped at `MAX_MESSAGE_SIZE =
1600100` by `state_bm_header`, so this bound is provably incapable of rejecting
a well-formed message — which is precisely why it is the right bound rather
than a per-command `MAX_*_COUNT`. Then move the dead `payloadOffset >
payloadLength` check *inside* the loop so a non-advancing offset also
terminates.

**Test flavor.** **Golden-vector-first, non-negotiable** (acceptance side).
Freeze the five legal frames and assert identical decoded structures before and
after. Only then the classic-TDD red test.

**Size.** One commit. ~15 lines of code, ~80 of test.

*Acceptance:* golden decodes of a 1000-entry `addr`, a large `inv`, a
multi-stream `version`, a long `error` and a `getdata` are identical pre/post
change; a `version` frame whose stream count is `2**64-1` (and the same for
`error`, `inv`, `getdata`, `addr`) raises `BMProtoInsufficientDataError` in
under 100 ms with RSS growth under 1 MB, driven through
`BMProto.state_bm_command()` with a wall-clock assertion, not by eyeball.

---

## 6.2 Make thread death visible

**What.** `src/debug.py:68` installs `sys.excepthook` only. Since Python 3.8
that hook does not receive thread exceptions — `threading.excepthook` does, and
it still holds the stdlib default that writes to `sys.stderr`. Under `-d`,
`bitmessagemain.py:353-360` `dup2`s `/dev/null` over stdout and stderr, so a
dead worker thread produces **nothing, anywhere**: not `debug.log`, not stderr,
not an exit code. The only other channel is `queues.excQueue`, written at
`network/networkthread.py:22`; its only readers in the whole tree are
`src/tests/core.py:180` and `src/bitmessageqt/tests/main.py:117`. The shipped
daemon never drains it. There is no watchdog — the sole `is_alive()` in `src/`
is `shutdown.py:26`.

**Correction from review.** Under `-f` (the container's `CMD`, and the mode
AGENTS.md prescribes) the default hook *does* print to stderr, so this is not
universally invisible. What *is* universally true: **no thread traceback ever
reaches `debug.log` in any mode**, and under `-d` it reaches nothing at all.

**Why it matters here.** This is the multiplier on 6.6, 6.7, 6.10 and on the
network-thread death in 6.4. Every one of those currently presents to the
operator as "my node went quiet", with post-mortem impossible. Ten lines buys
the ability to diagnose the rest of this phase.

**Fix shape.** In `debug.configureLogging()`, also set `threading.excepthook` to
log `CRITICAL` with `exc_info=(a.exc_type, a.exc_value, a.exc_traceback)` and
the thread name. Separately, drain `excQueue` in the main `while state.shutdown
== 0` loop (`bitmessagemain.py:283`) and log what comes out. Do **not** add a
thread-restarting watchdog (see "what I would NOT do").

**Test flavor.** Classic TDD.

**Size.** One commit. ~10 lines.

*Acceptance:* a thread named `singleCleaner` that raises `ValueError("probe")`
produces a `CRITICAL` record in `debug.log` containing the thread name and the
traceback, under both `-f` and `-d`; a value put on `excQueue` is logged by the
main loop within one cycle; the queue does not grow unbounded.

---

## 6.3 `-t` must not be able to delete the user's keys

**What.** `src/tests/common.py:7-22` lists `keys.dat`, `debug.log`,
`messages.dat`, `knownnodes.dat`, `.api_started`, `unittest.lock` and
`os.remove`s each from `state.appdata`. `src/bitmessagemain.py:303` calls
`test_core.cleanup()` **unconditionally** at the end of every `-t` run, and
`state.enableGUI = True` at `:291` exists specifically so `doCleanShutdown()`
does not `os._exit(0)` first — the code is arranged so the deletion always runs.
Verified end to end: a sandbox profile seeded with a real `privsigningkey` came
back containing only `knownnodes.dat` and `knownnodes.dat.bak` (the `3a8abef`
snapshot, which protects the peer cache and nothing else). `keys.dat` and
`messages.dat` were gone.

`PLAN.md:317` describes this as `-t` "writes `keys.dat`, `messages.dat` and
`debug.log` there" and says "the narrow damage is fixed". Both understate it: it
**deletes** them, and the narrow damage that was fixed was `knownnodes.dat`
only. `bmconfigparser.save()` removes its own `.bak` on success (`:173`), so
after any clean shutdown there is no sibling copy to recover from. Bitmessage
private keys exist nowhere else.

A second failure mode: `bitmessagemain.py:141-160` writes `apienabled = true`,
`apiusername = username`, `apipassword = password` into the live config *before*
the suite runs. A `-t` run interrupted before `:303` leaves the real profile
with a wide-open, weak-credential API.

**Correction from review.** `state.thisapp = singleinstance(...)` at `:181`
aborts `-t` if a node is already running, so the trigger requires the daemon to
be stopped — the normal state for someone about to run a self-test.

**Why it matters here.** This is a shipped CLI flag whose usage text at
`bitmessagemain.py:384` calls it "dryrun", and `PLAN.md:100`'s own validation
block still lists the unsandboxed form — contradicting `AGENTS.md:48-49`, which
mandates `BITMESSAGE_HOME=$(mktemp -d)/`. The primary "read first" document
hands out the destructive command. Agents working in this repo run it.

**Fix shape.** In `Main.start()`, when `-t` is given and `BITMESSAGE_HOME` is
unset, force `state.appdata` to a `tempfile.mkdtemp()` (log the path).
Independently, make `cleanup()` refuse to delete from the resolved default
appdata directory. Belt and braces, because either alone is one edit away from
regressing. Then fix `PLAN.md:100` and the `:317` backlog wording.

**Test flavor.** Classic TDD.

**Size.** One commit. ~10 lines plus doc corrections.

*Acceptance:* a `keys.dat` containing a sentinel `privsigningkey` placed in the
resolved default appdata directory still exists, byte-identical, after `uv run
python src/bitmessagemain.py -t` runs to completion with `BITMESSAGE_HOME`
unset; `tests.common.cleanup(home=<default appdata>)` deletes nothing;
`PLAN.md:100` shows the sandboxed form.

---

## 6.4 Validate the onionpeer port — and stop a bad peer killing the network thread

**What.** `src/class_objectProcessor.py:174` decodes `port` from an
attacker-supplied onionpeer object as a raw varint with no range check and
passes it to `knownnodes.addKnownNode` at `:182`. `addKnownNode`
(`network/knownnodes.py:105-143`) validates stream membership and `maxnodes`,
nothing else. Reproduced: a crafted onionpeer body yields
`Peer(host='8.8.8.8', port=18446744073709551615)` in `knownNodes[1]`, and
`json_serialize_knownnodes` writes it to `knownnodes.dat`, from which
`json_deserialize_knownnodes` (`:75-89`) reads it back unvalidated. It survives
restarts, up to the 28-day age-out.

`checkObjectByType` (`network/bmobject.py:120-131`) has no case for
`OBJECT_ONIONPEER` (`0x746f72`), so the object reaches `processonion` after only
PoW/EOL/stream checks.

Downstream, in the **default** direct-connect configuration,
`connectionpool.loop()` constructs `TCPConnection(chosen)`, whose `__init__`
calls `self.connect()` → `socket.connect_ex((host, 2**64-1))` → `OverflowError:
connect_ex(): port must be 0-65535`. `OverflowError` is not an `OSError`, and
`connectionpool.py:368` catches only `except socket.error`, so it escapes
`loop()`; `BMNetworkThread.run` (`network/networkthread.py:17-23`) puts it on
the unread `excQueue` and re-raises. The Asyncore thread is gone permanently.

**Refinements from review, all widening the problem:**
- The IPv4-mapped host is not required — `connect_ex(('x.onion', 2**64-1))` also
  raises, because the port range is checked before name resolution.
- Under SOCKS5/SOCKS4a the poisoned port instead reaches `struct.pack('>H', ...)`
  at `network/socks5.py:210` / `socks4a.py:85`, inside asyncore's dispatch, where
  `handle_error` merely closes that channel — a permanent per-connection failure
  rather than thread death.
- A third path nobody flagged: `sendAddr` (`network/tcp.py:250`) samples
  `knownNodes` and `assembleAddrMessage` does `pack('>H', peer.port)` at
  `protocol.py:362`, killing whichever connection sampled the poisoned peer
  mid-handshake.

`PLAN.md:247` records that Phase 4.5 hardened `checkIPAddress` against exactly
this payload's *host* field. The port on the same payload was left alone.

**Why it matters here.** Remote, unauthenticated (one PoW-valid object, which
the network relays for the attacker), permanent, restart-persistent, and — per
6.2 — completely silent. The process keeps answering the API while it has been
off the network for days.

**Fix shape.** Three small changes, one commit: reject `port` outside `1..65535`
in `processonion` before constructing `Peer`; sanitize on load in
`json_deserialize_knownnodes` so already-poisoned caches heal; and broaden
`connectionpool.loop`'s `except socket.error` to also swallow
`OverflowError`/`ValueError` so no malformed peer can ever be thread-fatal.

**Test flavor.** **Golden-vector-first** for the acceptance side (a valid
onionpeer object must still land unchanged), then classic TDD for the rejection.

**Size.** One commit. ~10 lines across three files.

*Acceptance:* a valid onionpeer object (v3 service id, port 8444) produces an
identical `knownNodes` entry pre/post change; an onionpeer object with port
`2**64-1` (and `0`, and `65536`) adds nothing to `knownNodes`; a
`knownnodes.dat` hand-poisoned with an out-of-range port loads with that entry
dropped; a `Peer` with an out-of-range port passed to `connectionpool.loop()`'s
connection construction does not propagate out of `loop()`.

---

## 6.5 The `json` apivariant has never worked — the container ships with no API

**What.** `src/api.py:257-268` rebinds `RPCServerBase` to
`jsonrpclib.SimpleJSONRPCServer` when `apivariant == 'json'`; `:294-299` then
constructs it with `allow_none=True`. Confirmed against the locked
jsonrpclib-pelix 1.2.0: the signature is `(self, addr, requestHandler=...,
logRequests=True, encoding=None, bind_and_activate=True, address_family=...,
config=...)` — no `allow_none`, no `**kwargs`, and its MRO is
`socketserver.TCPServer`, not `SimpleXMLRPCServer`, so nothing absorbs the
kwarg. The only guard is `except socket.error` at `:300`, which does not catch
`TypeError`. The `singleAPI` thread dies before any socket binds;
`StoppableThread` does not wrap `run()`.

`git log -S "allow_none=True" -- src/api.py` → `ec3b11d` "Phase 4.8: msgids that
round-trip, and a marshallable None". The XML-RPC `None`-marshalling fix broke
the JSON variant, re-breaking a path `phase-3-report.md:95-110` records Phase 3
having fixed end-to-end.

Verified in the shipped image, not reconstructed: `podman build` then `podman
run -p 18442:8442 <img> -f` logs the `TypeError` from `api.py:294` and `curl -m
5 http://127.0.0.1:18442/` gets nothing. The container reaches it because
`Dockerfile:43`'s `pybitmessage -t` bakes `apivariant = legacy` into `keys.dat`
(`bitmessagemain.py:157`), which `packages/docker/launcher.sh:10`'s
**substitution** sed then rewrites to `json`; `Dockerfile:21`'s `--extra json`
makes the import succeed so the `except ImportError` XML-RPC fallback never
fires. (A *fresh* first-boot `keys.dat` has no `apivariant` line at all, which
is why this needs the `-t` step to be reachable — worth knowing, because the
Dockerfile is one edit from hiding the bug.)

The suite is green because `tests/regression/test_api_rpc_response.py:34` drives
a `_StubRPCServer(socketserver.TCPServer)` and never constructs the real server
— while its own docstring asserts "The container ships exactly this
configuration."

**Correction from review.** Severity **high**, not critical: it is opt-in
config, it fails closed (no socket, so no security exposure), it touches no wire
byte, and `apivariant = xml` works around it.

**Why it matters here.** On a headless node the API is the whole control
surface: `shutdown`, `sendMessage`, `getAllInboxMessages`. It fails closed and
silent. `PLAN.md:76` currently claims "the API surface under both apivariants"
is verified working — that claim is false and should be corrected in the same
commit.

**Fix shape.** Build a kwargs dict and add `allow_none` only when
`RPCServerBase is xmlrpc_server.SimpleXMLRPCServer` (jsonrpclib emits JSON
`null` natively and needs no flag). Widen the retry loop's `except` to
log-and-abort on non-`socket.error` so a future constructor mismatch lands in
`debug.log` instead of a discarded stderr.

**Test flavor.** Classic TDD, and the test is the point: construct the **real**
`StoppableRPCServer` on port 0 under both variants. The current test file is
structurally incapable of catching constructor regressions, and `-t` forces
`apivariant = legacy`, so the daemon's own suite cannot reach this path either.

**Size.** One commit. ~10 lines of code, ~40 of test.

*Acceptance:* `tests/regression/` constructs the real `StoppableRPCServer` on
port 0 under `apivariant = xml` and `apivariant = json` (skipping json when the
extra is absent) and both bind; a live daemon with `apivariant = json` answers
`clientStatus()`; `podman run <img> -f` + `curl` gets an HTTP response from
8442; `PLAN.md:76` is corrected.

---

## 6.6 `sqlThread`: one bad row must not wedge the daemon into a SIGKILL

**What.** `src/class_sqlThread.py:587-618` wraps only `self.cur.execute(item,
parameters)`. Line 620, `helper_sql.sqlReturnQueue.put((self.cur.fetchall(),
rowcount))`, is outside the try. sqlite reports row-level errors lazily at
*fetch* time, not execute time — the UTF-8 decode of a TEXT column, and
`database disk image is malformed` on a corrupt page. So `execute()` succeeds,
`fetchall()` raises, and the SQL thread's `run()` returns.

`src/helper_sql.py:53-62` then does an **untimed** `sqlReturnQueue.get()` while
holding the global `sql_lock`. `sql_available` was set True at
`class_sqlThread.py:45` and is never reset, so every `assert sql_available`
keeps passing. Reproduced end to end: a sandbox profile with one `sent` row
whose `subject` is `CAST(x'636166e9' AS TEXT)` and `status='msgqueued'` (which
`class_singleWorker.py:137-141` unconditionally queues ~10 s after every
startup, `sendMsg()` at `:724` selecting `subject, message`) produced
`sqlite3.OperationalError: Could not decode to UTF-8 column 'subject'` at line
620, then the daemon **survived four SIGTERMs** (`shutdown.py:68` issues
`SELECT address FROM subscriptions`, which blocks on the same lock;
`bitmessagemain.py:89-96`'s one-shot `_shutdown_started` makes later signals
no-ops) and needed SIGKILL. Nothing in `debug.log`.

**Corrections from review.** `self.conn.text_factory = str` at `:48` is **not**
the cause — `str` is Python 3's default; it is a dead py2 leftover and removing
it changes nothing. And it is **not remotely triggerable**:
`helper_msgcoding.py:172-177` decodes with `errors='replace'`,
`api.py:610-623`'s `_require_utf8` rejects non-UTF-8 on send, and bytes params
store as BLOB. The trigger set is a legacy Python-2 `messages.dat` (the
version-1-onward schema ladder at `class_sqlThread.py:196-410` makes that a
*supported* upgrade) or on-disk corruption — the latter the more common case in
the field.

**Why it matters here.** Every other error branch in that loop deliberately
`os._exit(0)`s. The escaping `fetchall` is an omission, not a design choice, and
its outcome is strictly worse than the exit: a live process, a bound port,
normal RSS, and a node that will never answer another query or shut down.

**Fix shape.** Move `fetchall()` into a local inside the existing try so it
routes into the fatal-log + exit handler two lines above (which 6.7 makes
non-zero). Then give `sqlQuery`/`sqlExecute` a bounded
`sqlReturnQueue.get(timeout=...)` that raises rather than blocking forever, so a
dead SQL thread surfaces as an exception per caller instead of a global
deadlock.

**Test flavor.** Classic TDD.

**Size.** One commit. ~15 lines plus a regression test.

*Acceptance:* with a `sent` row whose `subject` is invalid UTF-8 and
`status='msgqueued'`, a daemon started with `-f` logs a `CRITICAL` naming the
failing statement and exits non-zero within 30 s; `sqlQuery` called after the
SQL thread has died raises within the timeout instead of blocking, and
`sql_lock` is released.

---

## 6.7 A transient sqlite error must not exit 0

**What.** `src/class_sqlThread.py:590-618`: the `except Exception as err`
branches on `str(err) == 'database or disk is full'`, and the `os._exit(0)` at
`:618` is at the *except* indentation, so it runs for **every** other error.
There are 10 `os._exit(0)` sites in the file; not one uses a non-zero status. No
`PRAGMA busy_timeout` is set anywhere — `grep -rn
'busy_timeout\|journal_mode\|synchronous' src` returns only `PRAGMA
secure_delete` at `:51` — so the sqlite3 module's default 5 s applies and then
raises `OperationalError: database is locked`. Reproduced: an external `BEGIN
EXCLUSIVE` makes the insert raise after exactly 5.01 s with that message, which
is `!=` the disk-full string, so the `else` branch runs and the process exits
**0**.

`packages/systemd/bitmessage.service:9` is `Restart=on-failure`, so a fatal DB
error is treated as an intentional clean stop and the node never comes back.

**Corrections from review.** This is upstream code (byte-identical in the 0.6
reference), not a port regression. Docker's `restart: always`/`unless-stopped`
*do* restart on exit 0, and the repo's Dockerfile/compose set no restart policy
— so the systemd unit (itself stale py2) is the in-repo artifact that actually
exhibits the no-restart behaviour, plus any operator using `on-failure`. It is
**not** remotely reachable: `bmproto.py:438-439` bounds peer-supplied object
fields before the inventory insert, and the relevant tables all use `ON CONFLICT
REPLACE/IGNORE`. Realistic triggers are an operator's `sqlite3` session, an
sqlite-aware `.backup` of a large `messages.dat`, a read-only remount, or
corruption. Plain file copies and LVM/btrfs/ZFS snapshots take no sqlite locks;
a second instance is blocked by `singleinstance.py`.

**Why it matters here.** Exiting is the right call — if `sqlThread` merely
returned, every caller would deadlock (that is 6.6). The defects are the
*status* and the missing lock patience.

**Fix shape.** `os._exit(1)` for every non-deliberate exit in the file; add
`PRAGMA busy_timeout = 30000` next to `secure_delete` at `:51`; retry
`SQLITE_BUSY`/`SQLITE_LOCKED` a bounded number of times before giving up. While
here, refresh `packages/systemd/bitmessage.service` — it still says
`ExecStart=/usr/bin/python2` and `Type=forking`, neither of which matches the
3.14 daemon or `PLAN.md:348`'s "the container runs `-f`" decision.

**Test flavor.** Classic TDD.

**Size.** One commit. ~20 lines plus the unit file.

*Acceptance:* holding `BEGIN EXCLUSIVE` on `messages.dat` for 10 s while the
daemon writes no longer terminates it (the retry succeeds); an unrecoverable
sqlite error terminates with a non-zero status and a `CRITICAL` log line;
`grep -c 'os._exit(0)' src/class_sqlThread.py` returns only the count of the
deliberate shutdown paths.

---

## 6.8 Durable, mode-correct config writes

**What.** Three defects in one write path, fixed by one helper.

1. **Process umask.** `os.umask(0o077)` exists in exactly two places:
   `bitmessagemain.py:331` (inside `daemonize()`, so `-d` only) and
   `helper_startup.py:117` (inside `if needToCreateKeysFile:`, so first run
   only). A normal `-f` start on an existing profile runs at the inherited umask
   — measured `Umask: 0022` from `/proc/<pid>/status`. And `-d` is affected too
   for the startup save, because `src/debug.py:48` calls
   `helper_startup.loadConfig()` at import time, long before `Main.start()`
   reaches `daemonize()`.
2. **World-readable backup.** `bmconfigparser.save()` copies `keys.dat` with
   `shutil.copyfile` at `:161`, which does **not** preserve mode — it creates a
   fresh file at `0666 & ~umask`. Instrumenting `os.remove` to stat before
   deleting caught `keys.dat.<ts>.bak` at mode `0o644` containing
   `privsigningkey = 5JXB...`. `inotifywait` on a real `-f` start caught three
   such files in the first second. `keys.dat` **itself** stays 0600 (the
   `open(fileName,'w')` at `:169` truncates in place and preserves mode) — the
   headline "keys.dat is world-readable" is wrong; only the transient `.bak` is.
3. **Non-atomic, unsynced.** `:169` truncates the live file, `:173`
   `os.remove`s the backup as soon as the `with` block returns — after a plain
   `close()`, no `fsync` on the file, no `fsync` on the directory, no
   `os.replace`. Nothing in the tree ever reads a `.bak` back, so "recovery" is
   manual. `network/knownnodes.py:101` is the same truncate-then-stream-JSON,
   called from `shutdown.py:34` and from `singleCleaner`.

**Corrections from review, all narrowing.** `os.remove` is *outside* the `with`,
so ENOSPC and SIGKILL both leave the `.bak` intact — only an unclean power loss
in the post-close writeback window can lose both. This host is btrfs (COW,
old-or-new), and ext4's `auto_da_alloc` exists specifically for the
`open(O_TRUNC)`/write/close pattern. `helper_startup.py:114-115` creates the
profile directory with `makedirs` *before* the umask call, so it is 0755 in
every mode — but the real gate is `$HOME`, 0700 on this Fedora host and 0755 on
Debian/Ubuntu. A corrupted `knownnodes.dat` also self-heals: `readKnownNodes`
catches `ValueError`, `createDefaultKnownNodes()` leaves `knownNodesActual`
False, and `connectionpool.py:288-290` then runs `startBootstrappers()` against
the DNS seeds — the cost is lost ratings and one bootstrap round, not a dead
node.

**Why it matters here.** `PLAN.md`'s own Phase 4.1 acceptance text names both
sites: "`keys.dat` written 0600 with the umask restored
(`bitmessagemain.py:299`, `bmconfigparser.py:136`)". Only the
`bitmessagemain.py` half landed. This is an incomplete fix against a written
plan, not a new discovery — and the `.bak` is where the WIF private keys and the
API password actually leak.

**Fix shape.** One unconditional `os.umask(0o077)` early in `Main.start()` (and
in the GUI entry point), before `makedirs`, replacing both scoped calls. One
shared write-atomically helper: `tempfile.mkstemp(dir=...)` at 0600 → write →
`flush` → `os.fsync(fd)` → `os.replace(tmp, name)` → fsync the directory fd. Use
it for both `bmconfigparser.save()` and `saveKnownNodes()`, and drop the
copy-then-delete dance (keep the timestamped backup if you like, but create it
0600 and delete it only after the replace succeeds).

**Test flavor.** Characterization-first — `keys.dat` and `knownnodes.dat`
content must round-trip byte-identically through the new writer before anything
else is asserted — then classic TDD for the mode and atomicity properties.

**Size.** One commit, or a short day if the helper is split from its two call
sites.

*Acceptance:* `keys.dat` and `knownnodes.dat` written by the new helper are
byte-identical to the old writer's output for the same config; every file
created under `state.appdata` during a `-f` start on an existing profile (caught
with `inotifywait`) has mode 0600 and the directory is 0700; killing the process
mid-write (SIGKILL between the temp write and `os.replace`) leaves the original
file intact and parseable; the `-f`-mode variant of
`test_api_hardening.py:239-265` asserts the backup's mode directly.

---

## 6.9 The API server: one stalled client must not wedge it

**What.** Three lines, measured against a live daemon.
`StoppableRPCServer.serve_forever` (`api.py:276-280`) loops on
`self.handle_request()` — one request at a time, no threading mixin.
`BaseHTTPRequestHandler` sets no `timeout` (and `socket.getdefaulttimeout()` is
None; nothing in `src` calls `setdefaulttimeout`), so `rfile.readline()` blocks
forever. And every rejected request sleeps twice — `time.sleep(2)` at
`:523`/`:539` in `APIAuthenticateClient` plus `time.sleep(2)` at `:458` in
`do_POST` — all on the single serve thread.

Measured: one raw socket sending `POST / HTTP/1.1\r\nHost: x\r\n` and then
nothing blocked an authenticated `helloWorld` for the full 20 s client window,
recovering in 1 ms when the attacker socket closed. Five concurrent
unauthenticated POSTs returned 401 at 4.00 / 8.00 / 12.00 / 16.00 / 20.01 s —
perfectly serial, 4.00 s each. `do_POST` also reads the whole `content-length`
body (`:440-450`) *before* `APIAuthenticateClient()` at `:456`.

**Corrections from review.** The API is **off by default** (`apienabled` is
absent from `src/default.ini`, so `safeGetBoolean` returns False) and binds
`127.0.0.1`, so this is a local-process or browser-amplification vector, not a
remote one — high only in an off-loopback configuration. The
drive-by-browser framing does not hold for the *indefinite* wedge (no plain-HTTP
streaming request bodies in current browsers, plus Chromium's local-network
gating); the 4-s-per-request amplification is browser-reachable. Memory is
bounded by bytes actually transmitted, not amplified. And the sleeps are the
**only** brute-force throttle on credentials sent over plaintext HTTP —
`docs/modernization/04-protocol-and-api.md:96` already noted them as a self-DoS
lever. Do not simply delete them.

**Why it matters here.** `tests/regression/test_api_liveness.py` already pins
"The API must never be able to block forever" — but only for internal handlers,
never for a hostile client. This closes the half of that contract that was never
tested.

**Fix shape.** Set `timeout = 10` on `BMXMLRPCRequestHandler` (socketserver
honours the class attribute) and implement `handle_timeout()` to drop the peer.
Reject an absent or oversized `content-length` with 411/413 *before* reading.
Replace the on-thread sleeps with per-source-address failure tracking and an
immediate close, so the throttle survives without occupying the serve loop.

**Test flavor.** Classic TDD.

**Size.** One commit. ~25 lines plus tests.

*Acceptance:* a half-open connection sending partial headers does not delay a
second, authenticated call by more than the handler timeout; five concurrent
unauthenticated POSTs complete in well under 20 s total; a request with
`content-length: 10000000000` is rejected without allocating; repeated bad
credentials from one source are still throttled (assert the throttle, so the fix
cannot silently remove it).

---

## 6.10 Harden the remaining unguarded thread loops

**What.** `src/class_singleCleaner.py:48` calls `gc.disable()` process-wide at
thread start; the only `gc.collect()` is at `:146`, the last statement of the
`while state.shutdown == 0:` body at `:65`, which has **no** try/except of its
own (only a narrow one at `:107-129` around `cleanupKnownNodes`). Everything
that keeps the node bounded lives in that body: `state.Inventory.flush()`
(`:71`), `state.Inventory.clean()` (`:84`), pubkey pruning (`:87`),
`resendPubkeyRequest`/`resendMsg` (`:101-105`), `connection.clean()` for every
peer (`:132-133`), and the `discoveredPeers` reaper (`:136-143`). One escape
kills all of it **with GC still disabled**, and nothing restarts the thread.
`addrthread.py` and `announcethread.py` have the same gap, while their siblings
`invthread.py:52-61`, `downloadthread.py:41-49` and `uploadthread.py:25-34` all
already catch broad `Exception` and continue, with the comment "must not kill
the … for the life of the process".

**Corrections from review, and they matter for how this is sold.** The specific
trigger originally offered — a `RuntimeError` from the unlocked comprehension at
`:138` racing `network/udp.py:100`'s unlocked write to `state.discoveredPeers` —
is real in shape (reproduced at ~0.77 RuntimeErrors per insert with a spinning
reader) but effectively unreachable in practice: the comprehension costs ~1.3 µs
and runs once per 300 s, giving a duty cycle around 4e-9 and a spontaneous MTTF
measured in centuries. It needs an on-LAN attacker spraying private-source-IP
`addr` packets — who already has a more direct attack, since `discoveredPeers`
is unbounded and only reaped after 300 s. Also, the consequence is inverted from
the original claim: `storage/sqlite.py:114` (inside `flush()`) is the only
`INSERT INTO inventory`, so a dead cleaner makes `messages.dat` *stop* growing
while the in-memory `_inventory` dict grows in RAM. And `downloadthread.py:29-39`
already wraps the identical comprehension shape in `except RuntimeError: pass`.

**Why it matters here.** Not a live DoS — a latent-robustness gap, and the last
three threads left out of a hardening pass the project already did. Four lines
per thread, and it removes a whole class of "node went quiet" from the tail.

**Fix shape.** Wrap each loop body in `except Exception:
self.logger.exception(...)`, matching `invthread`. Put `gc.enable()` in a
`finally` so a dying cleaner does not leave GC off. Give
`state.discoveredPeers` a lock shared with `network/udp.py:100` and
`network/connectionchooser.py:24-28`, and bound its size — the unbounded growth
is the bigger of the two issues.

**Test flavor.** Characterization-first: pin that a normal cleaner cycle still
flushes, prunes and reaps exactly as it does today, then add the guard.

**Size.** One commit.

*Acceptance:* an exception raised from inside the `singleCleaner` loop body logs
a traceback and the thread survives to the next cycle with GC still enabled; the
same for `addrthread` and `announcethread`; `state.discoveredPeers` cannot
exceed a documented maximum; concurrent `udp.py`-shaped writes during a reaper
pass raise nothing.

---

## 6.11 Delete the curses UI

**Decision taken (2026-08-15): delete.**

**What.** `src/bitmessagecurses/` was never ported. `__init__.py:14` is `import
ConfigParser` (verified: `ModuleNotFoundError`), plus 19 calls to the py2
builtin `unicode(...)` between `:368` and `:1236` and `except
ConfigParser.NoOptionError` at `:674`. There is an earlier failure on the same
path: `src/depends.py:380` does `dialog_util_version.decode('utf-8')`, but
pythondialog 3.5.3 returns a `DialogBackendVersion` object — `AttributeError`,
uncaught.

Reachable unguarded from `bitmessagemain.py:267-272`. `-c` is advertised by the
daemon itself at `:176` ("You can also run PyBitmessage with the new curses
interface by providing -c") and in `usage()` at `:380`; `pyproject.toml:51-52`
declares a `curses = ["pythondialog"]` extra and `:103` ships the package.

It is dead **three** ways, in this order, and the most common one is worst:
without pythondialog, `check_curses()` returns False and `bitmessagemain.py:269`
calls a bare `sys.exit()` while `sqlThread` (`:208`) and `objectProcessorThread`
(`:229`) are already running with `daemon = False` — so the process **hangs**.
Measured: `BITMESSAGE_HOME=$(mktemp -d)/ timeout -s KILL 30 uv run python
src/bitmessagemain.py -c` returns rc=137 at 30 s. With the extra installed you
get the `AttributeError` at `depends.py:380` and then the same hang; past that,
the `ConfigParser` import.

It survived because every lint gate excludes it (`setup.cfg:19`, the bandit
`-x`, the pylint ignore) and `tests/regression/test_python3_port_status.py`'s
`IMPORTABLE_NOW` list omits it while its docstring claims "That list is now
empty: every module imports." (Fairness:
`docs/modernization/05-python3-migration.md:46,47,99,124` names the exact lines
— it was known, just never carried into `PLAN.md`'s backlog.)

**Why delete rather than port.** Nothing in the project depends on it, the
daemon is the product, and a ported curses UI would be the second-least-tested
surface in the tree. This matches `AGENTS.md`'s "prefer deleting straddle code
to porting it" and the same call already made for `class_smtpServer` in 4.4.

**Fix shape.** Remove `src/bitmessagecurses/`, the `-c` flag, both pieces of
usage text, the `curses` extra and the package entry, and the three lint
exclusions. Fix the bare `sys.exit()` at `:269` regardless, so no future
"cannot be used" path can hang. Fix `depends.py:380`'s py2 `.decode()`
regardless — it is daemon-adjacent code. Extend
`test_python3_port_status.py` to cover every package shipped by
`pyproject.toml`, with no hand-maintained omissions, so the claim is *enforced*
rather than asserted.

**Test flavor.** Classic TDD on the port-status test.

**Size.** One commit.

*Acceptance:* `uv run python src/bitmessagemain.py -c` exits non-zero within 5 s
with a clear message — never hangs; `test_python3_port_status.py` covers every
package under `src/` that is shipped in `pyproject.toml`, with no
hand-maintained omissions; the `setup.cfg`/bandit/pylint exclusions for
`bitmessagecurses` are gone because the code is gone.

---

## 6.12 Name the missing symbol when OpenSSL fails to load

**What.** `src/pyelliptic/openssl.py:848` is `except Exception:  # nosec B110` /
`pass` per candidate library, and `:850-851` then raises the generic *"Couldn't
find and load the OpenSSL library. You must install it."* Simulated the failure
without editing anything (wrapping `ctypes.CDLL` so the OpenSSL-3.0-deprecated
symbols raise `AttributeError`, then driving the real
`depends.check_dependencies()`): the run ends in exactly that message on a
machine where OpenSSL is plainly installed. `src/depends.py:303` imports
`pyelliptic.openssl` inside `check_openssl()` and inherits it.

`depends.py:454-459` does log the traceback via `logger.exception`, so an
operator sees `check_openssl failed unexpectedly` plus `openssl.py:850` —
everything except the one fact that would tell them what is wrong.

**Fix shape.** Record the last per-candidate exception in `loadOpenSSL`, and
when all candidates fail, raise with the candidate list and the underlying
error, distinguishing "no library found" (`OSError`) from "library found but
missing symbol X" (`AttributeError`). Extend
`tests/regression/test_pyelliptic_ecc.py::test_ec_binding_symbols_present` into
an explicit tripwire naming the live OpenSSL-3.0-deprecated symbols, so the day
one disappears the suite says which one.

**Test flavor.** Classic TDD.

**Size.** One commit. ~20 lines.

*Acceptance:* with `ctypes.CDLL` stubbed so `EC_KEY_new_by_curve_name` raises
`AttributeError`, the failure message names that symbol and the candidate path
it came from; with all candidates absent, the message says no library was found
and lists what was tried; the tripwire test fails with a named symbol if any of
the live deprecated symbols stops resolving.

---

## 6.13 (Deferred — a project of its own) The EC layer off OpenSSL-3-deprecated APIs

Stays deferred, exactly as `PLAN.md:330` records, and **the adversarial review
agreed**: both skeptics rated it Low on present-day reachability. This host's
libcrypto 3.5.7 still exports symbols deprecated in 0.9.8 (`RSA_generate_key`,
`RAND_pseudo_bytes`, `HMAC_Init` and a dozen more), no mainstream distro ships
`no-deprecated`, and OpenSSL 4.0 has no announced date.

The audit did produce a useful census: **19 OpenSSL-3.0-deprecated symbols are
bound, 15 of them on live ECDSA/ECIES paths.** The four "dead" ones are already
guarded with `try/except AttributeError` and modern-name fallbacks at
`:176-190`/`:236-260` — the file already demonstrates the defensive pattern
where someone thought about it. The census does not change the deferral, because
the remediation is already scoped to the whole layer. Take 6.12's diagnostic and
the tripwire test; leave the migration.

Recording the shape so the next phase does not re-derive it. **Too large for one
phase.** Proposed split, each stage independently shippable:

1. **Freeze the boundary.** Golden vectors for every EC operation: known-answer
   `pointMult`, WIF round-trips, a signature *verified* against a frozen public
   key and message (signatures are not reproducible — `PLAN.md:444`), an ECIES
   blob *decrypted* to a frozen plaintext, and the exact ECIES framing
   `IV||curve||len(X)||X||len(Y)||Y||ct||hmac` assembled in `ecc.py:530-537`.
   This stage changes no code and is worth doing on its own.
2. **Choose the backend.** `cryptography` covers SECP256K1 + ECDH + ECDSA +
   AES-CBC + HMAC in one maintained dependency and is the smallest diff.
   coincurve/libsecp256k1 covers `pointMult`/ECDSA/ECDH but not AES-256-CBC, so
   it needs pycryptodome alongside (already in `uv.lock` as the `ripemd` extra).
   A ctypes EVP_PKEY/OSSL_PARAM rewrite adds no dependency and is by far the
   largest, re-opening every byte-exactness question.
3. **Migrate one primitive at a time**, each against the stage-1 vectors.

Two constraints the next phase should not re-litigate: the ECIES framing is
assembled in Python, so nothing wire-visible changes; and the `sect283r1`
default is **not** a migration constraint — it is already unusable here (pinned
by `tests/regression/test_pyelliptic_ecc.py`) and every Bitmessage call site
pins secp256k1.

---

## Sizing summary

| Item | What | Size | Consensus-critical |
|---|---|---|---|
| 6.1 | Bound the wire parser's array counts | commit | **yes** (acceptance) — golden vectors first |
| 6.2 | `threading.excepthook` + drain `excQueue` | commit (~10 lines) | no |
| 6.3 | Sandbox `-t` | commit (~10 lines) | no |
| 6.4 | Validate the onionpeer port | commit | **yes** (acceptance) — golden vector first |
| 6.5 | Fix the `json` apivariant | commit | no |
| 6.6 | `fetchall` inside the try; bounded `sqlReturnQueue.get` | commit | no |
| 6.7 | Non-zero exit status + `busy_timeout` + retry | commit | no |
| 6.8 | Unconditional umask + atomic, fsynced config writes | commit → short day | no |
| 6.9 | API socket timeout; throttle off the serve loop | commit | no |
| 6.10 | Guard singleCleaner/addrthread/announcethread; bound `discoveredPeers` | commit | no |
| 6.11 | Delete the curses UI | commit | no |
| 6.12 | OpenSSL loader diagnostics + deprecated-symbol tripwire | commit | no |
| 6.13 | EC layer migration | **project of its own — split above** | yes, when it happens |

Realistic total for 6.1–6.12 with tests and a closing adversarial review:
**three to four working days**. Nothing except 6.13 is too large for one phase.

## What I would NOT do

- **Rewrite `decode_payload_content`.** It is an unreadable hand-rolled stack
  machine and the temptation is real. But it is the acceptance path for every
  object the network sends, a rewrite re-opens every byte-exactness question,
  and the actual defect is a missing bound worth ~15 lines. Bound it; leave it.
- **Start the EVP_PKEY/OSSL_PARAM rewrite (6.13).** `PLAN.md:330` deferred it
  and the evidence supports keeping it deferred. The symbol census produced
  during this audit is interesting but changes no decision.
- **Add `ThreadingMixIn` to the API server as the primary fix for 6.9.**
  Authentication is HTTP Basic over plaintext; concurrency multiplies an
  attacker's brute-force rate and removes the only throttle that exists.
  Timeouts and a per-source failure counter are the fix. A small bounded pool
  *after* those land is fine.
- **Add a watchdog that restarts dead threads.** Tempting once 6.2 makes deaths
  visible, but a thread that died from a violated invariant should not be
  restarted into the same state — that converts a diagnosable failure into an
  intermittent one. Log `CRITICAL` and exit non-zero; let the supervisor (fixed
  by 6.7) restart the process.
- **Remove `self.conn.text_factory = str` (`class_sqlThread.py:48`) as part of
  6.6.** `str` is Python 3's default text factory. It is a dead py2 leftover;
  deleting it fixes nothing and would make the commit look like it addressed the
  decode failure when it did not.
- **Chase the three pre-existing `tests.core.TestCore` failures**
  (`PLAN.md:319`). Verified pre-existing against a pre-port worktree at
  `d21abde` with byte-identical assertions. They are newly *visible*, not newly
  broken, and they are in the in-daemon harness, not the daemon.
- **Treat the 0644 `keys.dat.*.bak` as an emergency.** On this Fedora/Nobara
  host `HOME_MODE` is 0700 and `/home/hwang` is 710, so no other user can
  traverse in — not exploitable here at all. Fix it as part of 6.8's
  atomic-write helper, where it costs nothing extra; do not ship a standalone
  chmod patch.
- **Drop `gc.disable()` chasing performance.** Its payoff on 3.14 is unevidenced
  in either direction. 6.10's job is to ensure GC is not left *permanently* off
  by a dying thread. Whether to keep it at all is a measurement someone should
  take with numbers, not a cleanup.
- **Touch `packages/` (AppImage, snap, winebuild), `.buildbot/`,
  `.readthedocs.yml`, the kivy stack, or `migrationwizard.py`.** All already
  deferred with reasons in `PLAN.md:322-329`, none on the daemon's critical
  path, and nothing in this audit changed the calculus. The one exception is
  `packages/systemd/bitmessage.service`, which 6.7 touches because it is the
  artifact that demonstrates the exit-status bug.

## Findings the review refuted or narrowed out of scope

Recorded so they are not rediscovered. None of these is Phase 6 work:

- **The OpenSSL-deprecated-symbol census as a present-day risk** — see 6.13.
- **`keys.dat` is world-readable** — it is not; only the transient `.bak` is
  (6.8).
- **`text_factory = str` causes the sqlite decode failure** — it does not; `str`
  is the Python 3 default.
- **The sqlite exit-0 bug is remotely reachable** — it is not;
  `bmproto.py:438-439` bounds peer-supplied fields before the inventory insert.
- **The `singleCleaner` `discoveredPeers` race is a live DoS** — the race is
  real but has a duty cycle near 4e-9; the unbounded growth of
  `discoveredPeers` is the actual issue (6.10).
- **The API DoS is remotely reachable** — the API is off by default and binds
  loopback (6.9).
