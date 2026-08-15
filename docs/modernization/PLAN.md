# PyBitmessage Modernization — Working Plan

> **Living document. Read this first.** It states the goals, the current state,
> the next batch of work, and the decisions already made, so a new session can
> pick up without re-deriving any of it.
>
> The other files here are different in kind: `00`–`07` are the *original
> analysis* (a snapshot taken 2026-08-12 before any code changed, still accurate
> as background), and `phase-N-report.md` files are *history* — what each phase
> actually did and what its review found. This file is the *future*.
>
> Last updated: 2026-08-15, after Phase 6 (survivability and security
> hardening). See [phase-6-report.md](phase-6-report.md) for what it did and
> what its review found; [phase-6-plan.md](phase-6-plan.md) is the plan it was
> built to, and its §6.13 holds the staged plan for the deferred EC migration.

## Goals, in priority order

1. **A correct Python 3.14 headless daemon.** Correct means *on the wire*: the
   node must produce and accept byte-identical protocol objects and
   consensus-identical proof-of-work. A crash is cheap; silent divergence from
   the network is not.
2. **Security and stability hardening** — remove the RCE-shaped patterns, make
   credential handling and file permissions defensible, keep the crypto stack
   working as OpenSSL moves on.
3. **Modern, reproducible build tooling** (`uv`, PEP 621, locked deps). *Done in
   Phase 3.*
4. **The Qt GUI**, as an independent track that never blocks the daemon.

## Working agreements

- **Characterization tests before load-bearing changes.** Capture the current,
  verified-correct behavior as tests (golden vectors where output must be
  byte-exact), then change the code. Every phase so far has caught real bugs
  this way, including bugs in that phase's own new tests.
- **Frequent, granular commits**, each one a reviewable snapshot with its
  rationale in the message.
- **An adversarial review workflow closes every phase**: lens-specific
  reviewers over the phase diff, each finding verified by an independent
  skeptic that must try to refute it. Phases 0–3 each found real defects this
  way — Phase 3's review found the JSON-RPC API was completely broken.
- **Prefer deleting straddle code to porting it.**
- **Headless first.**

## Current state (Phase 6 complete — the node survives its bad days)

**Phase 6 made the daemon survivable.** Phases 0–5 made it *correct*; every
Phase 6 item had the same shape — the right thing on the happy path, a quiet
death on the unhappy one, with no log line, no non-zero exit and no recovery.
Twelve items landed. The ones that were shipped *broken* rather than merely
fragile: `apivariant = json` had never bound a socket since Phase 4.8, and
`-t` — the smoke-test command this file documented — **deleted** private keys
that exist nowhere else.

Headline measurements: a hostile 93-byte pre-handshake `version` frame went
from *never returns, RSS climbing* to **0.207 ms and no allocation**; five
bad-credential API requests from 20.01 s to 0.01 s; a poisoned `messages.dat`
from four ignored SIGTERMs to a logged `exit 1`; an existing profile's
`messages.dat` from 0644 to 0600. Suite **509 → 680 passed, 4 skipped**;
GUI 105.

Its 40-agent closing review confirmed 15 findings and, importantly, **no
wire-acceptance or consensus defect** — a differential decode of every live
pattern is byte-identical between `beffc57` and Phase 6's HEAD. Five of the
confirmed findings were regressions Phase 6 introduced (including a durability
improvement that reintroduced the unkillable-daemon failure); all are fixed in
`ddb3972`. Detail, including nine tests that would have shipped useless, is in
[phase-6-report.md](phase-6-report.md).

## Earlier state (Phase 5 complete — the GUI runs again)

**Phase 5 ported `src/bitmessageqt/` to PyQt6 on Python 3.14.** The desktop app
builds and runs: `MyForm` constructs with all six tabs, the promoted widgets
(`STreeWidget`, `STableWidget`, `MessageView`) survive, icons resolve, and a
`UISignalQueue` command round-trips to its slot. It was three ports in one —
PyQt4→PyQt6, Python 2→3, and Python-2 implicit-relative imports → explicit
relative. `grep -rn 'PyQt4\|PyQt5' src/` is clean outside test prose. Suites:
**509 daemon + 105 GUI**, with `flake8`/`pycodestyle`/`bandit` now gating
`bitmessageqt` and `plugins` too. Full detail in
[phase-5-report.md](phase-5-report.md); the idiom/API contract everything was
built to is [gui-port-contracts.md](gui-port-contracts.md).

## Earlier state (Phase 4 complete)

Phases 0 (boot), 1 (crypto/PoW), 2 (wire/TLS/codec) and 3 (dependencies,
packaging, uv) are complete and committed. Phase 4 is done: 4.1, 4.2, 4.3, 4.4,
4.5, 4.6 and 4.7 landed, and the 4.8 API-sweep backlog is now closed too.
Regression suite: **393 passed, 0 xfailed** (the last xfail retired with 4.4;
plus 5 opt-in Tor tests and 2 slow daemon tests) on Python 3.14.6 /
OpenSSL 3.5.7. The in-process `-t` core suite runs again too (Phase 4.3).

**The headline result: a full message round trip between two separate nodes
over Tor.** Two daemons, each with its own v3 onion service, connected only
through Tor, exchanged a real message — correct subject and body — and the
sender's row reached `ackreceived`, i.e. the acknowledgement came back. This
is the non-loopback proof Phase 2 had to defer, and it immediately paid for
itself by exposing two bugs no unit test had caught (the API's bytes/JSON
break and `b'...'` reprs going onto the wire).

**Verified working:** import and boot; address generation; the crypto stack
(ECIES, ECDSA, RIPEMD160, WIF) on OpenSSL 3.x; proof-of-work targets matching
py2 integer math exactly; the wire path, including a TLS 1.2 AECDH handshake;
packaging (sdist + wheel with the compiled extension), `uv sync` from the
lockfile, CI, and the container image; the API surface under the `legacy` and
`xml` apivariants (**not** `json` — that claim was false: Phase 4.8's
`allow_none=True` broke the jsonrpclib constructor, so the `json` variant's
server thread dies before binding. Phase 6 item 6.5 fixes it);
SOCKS5 against a real Tor with remote DNS; the `stem` plugin publishing and
persisting a v3 hidden service; end-to-end message + ack delivery between
nodes.

**Not yet proven:** SMTP delivery (the `class_smtpDeliver` *client*, which is
kept — the SMTP *server* was removed in 4.4); the GUI; long-duration stability
(the soak was minutes, not days).

**No xfails remain.** The last one, `class_smtpServer` (stdlib
`asyncore`/`smtpd`, removed in 3.12), was retired in 4.4 by removing the
config-gated optional feature rather than porting it to `aiosmtpd`.

## Validation commands

```bash
uv sync --group dev --extra qt      # environment from uv.lock (+ --extra json / qt / tor)
uv run pytest tests/                # regression suite (680 passed, 4 skipped)
QT_QPA_PLATFORM=offscreen uv run pytest src/bitmessageqt/tests/   # GUI suite (105 passed)
uv run pytest tests/ -m 'not slow'  # skip the tests that start a real daemon
PYBITMESSAGE_TEST_TOR=1 uv run pytest tests/ -m tor   # needs tor + the tor extra
uv run python checkdeps.py          # dependency + C++ toolchain check
uv build                            # sdist + wheel (compiles bitmsghash)

BITMESSAGE_HOME=$(mktemp -d)/ uv run python src/bitmessagemain.py -t   # boot, self-test, clean exit
#   ^ -t DELETES keys.dat and messages.dat from wherever it runs. Phase 6.3
#     made it refuse the *default* profile and mint its own temp dir when
#     BITMESSAGE_HOME is unset; an explicit one is still honoured (and still
#     cleaned), which is what the container relies on.
uv run python src/bitmessagemain.py -f   # foreground daemon (SIGTERM stops it)

uv run flake8 src && uv run pycodestyle src   # blocking lint (now covers bitmessageqt + plugins)
uv run bandit -r -q -s B101,B411,B413,B608 \
  -x '*/bitmessageqt/*,*/tests/*' src
uv run pylint --exit-zero src                 # advisory

podman build -t pybm . && podman run -d --name pybm pybm && podman stop pybm
```

## Phase 4 — API hardening, py2 removal, real-network proof

Each item is commit-sized and independently verifiable. **4.1 through 4.8 are
all done** — the 4.8 API-sweep backlog (below) is now closed too.

**4.1 API hardening.** ✅ *Done.* Landed with more than planned, because
driving the API of a running daemon showed the encoding layer was broken
rather than merely inelegant: `hexlify`/`b64encode` returned `bytes`, which
`json.dumps` cannot serialize, so `sendMessage`, `decodeAddress`, every
message getter and every listing returned `API Error 0021` (and, under the
XML-RPC variant, silently marshalled as `<base64>` instead). Plus
`fixPotentiallyInvalidUTF8Data` raised `AttributeError` on the `str` sqlite
returns for TEXT columns. Fixed with `to_hex`/`to_b64` helpers, along with
the planned items: `hmac.compare_digest`, malformed `Authorization` headers
answering 401 instead of 500, RFC 7617 colons in passwords, the defusedxml
non-loopback gate, `__code__`/`__defaults__`, and the umask (private files
were created 644/666 under `-d`).

<details><summary>Original 4.1 description</summary> `hmac.compare_digest` for the API credential check
(`api.py:453-457`, currently timing-unsafe over plaintext HTTP);
`.decode('ascii')` on every `hexlify`/`b64encode` return that reaches a client
(a silent contract break — clients receive `b'...'` reprs); `func_code` →
`__code__`; hard-fail rather than warn when `defusedxml` is missing and the API
binds a non-loopback address; `keys.dat` written 0600 with the umask restored
(`bitmessagemain.py:299`, `bmconfigparser.py:136`).
*Acceptance:* API round-trip tests assert `str` types for all hex/b64 fields; a
test asserts 0600 on a freshly created `keys.dat`.
</details>

**4.8 API sweep backlog.** ✅ *Done.* A 15-agent sweep drove all 51 API
methods against live daemons (58 verified working, 10 defects confirmed). Fixed
in earlier 4.8 commits, each verified against a running node: the `%`-in-a-label
brick and the `;` truncation (both in the config parser), `enabled = 2`, the
blacklist re-add crash, the address-book filter, `setBlackWhitelistKind` never
persisting, `sendMessage` not validating its recipient, bytes reprs on the read
path, the `joinChan` hang that took the whole API down, msgids that would not
round-trip (so `trashMessage` silently did nothing), `disseminatePubkey`
producing objects the network rejects, the wrong-arity handler, unreachable
error 13 in `deleteAddress`/`leaveChan`, string numeric parameters, and `None`
being unmarshallable under XML-RPC.

The tail of the sweep closed last (pinned by `tests/regression/test_api_backlog.py`):

* **`disseminatePreEncryptedMsg` had no length/parse/expiry sanity check.** A
  short string was unpacked into a garbage stream number and announced to
  peers (or, shorter, raised `struct.error` reported as an opaque *Unexpected
  API Failure*); a long-expired object hit a trivially easy PoW target, was
  announced with a fresh inventory hash, and was then dropped by every peer. It
  now guards a length floor, a parseable object (catching `varintDecodeError`
  too, so a malformed varint returns the method's own error 28 rather than the
  generic 26), a stream number ≥ 1, and a non-past expiry.
* **`deleteSubscription` accepted a malformed address and reported success.** It
  now calls `_verifyAddress` like every sibling.
* **Non-UTF-8 subjects/bodies were accepted on send** and delivered as the
  recipient's *message is corrupt* placeholder (helper_msgcoding decodes with
  `errors='replace'`). Contract decision: **reject on send with error 17**,
  matching `addSubscription`'s label check, in both `sendMessage` and
  `sendBroadcast`.
* **Cross-variant cosmetics:** `add()` now returns a number under both variants
  (the legacy wrapper passes `float` through, not just int/str); inbox
  `receivedTime` is coerced to a number to match sent `lastActionTime` (the
  inbox column has TEXT affinity, the sent one INTEGER, so identical
  `int(time.time())` inserts came back as str vs int); `statusBar`'s docstring
  now states it is a UI-only no-op on a headless daemon.

The 4-lens adversarial review of this diff confirmed two test-quality defects,
both fixed: the "unparseable object" test passed via the stream-number branch,
not the parse guard it named (the guard was unreachable until
`varintDecodeError` was added); and the expiry rejection's *rationale* was
false — `disseminatePubkey` did **not** reject expired objects, it clamped the
TTL to 300 and announced the dead object anyway. Rather than reword the comment,
the same expiry guard was added to `disseminatePubkey`, so the two siblings now
genuinely match; a happy-path test asserts a valid future object is still
accepted.

**4.2 Drop `six` and every PY2 branch.** ✅ *Done.* 39 files: a scripted
whole-line import rewrite for the mechanical majority (`six.moves.queue` →
`queue`, `configparser`, `reprlib`, the urllib/http/xmlrpc moves, `range`) plus
the bounded `six.assertRegex(self, …)` → `self.assertRegex(…)` test shims, and
the by-hand cases the plan flagged: `six.iteritems`/`itervalues` (incl. the
multi-line `settings.py` loop and the nested-paren `__init__.py` `sum(...)`),
the `@six.add_metaclass(CommandHandler)` decorator (it was on `BMRPCDispatcher`,
not `APIError`), the two `six.PY2` branches in `l10n.py`, and `string_types` →
`str`. `six` is gone from `pyproject.toml`, the lockfile, and the devcontainer.
`grep -rn "six\|PY2" src/` is empty; suite still 377/1; flake8 + pycodestyle +
bandit clean; daemon boots `-t` (exit 0, 58 API handlers registered). A 3-lens
adversarial review of the diff (import-mapping, semantic parity, completeness)
verified zero defects. Follow-ups left out to keep the commit focused: the
`.devcontainer` still installs `python2.7`/`python-setuptools`; `packages/*`
still carry py2-era `six` (deferred build recipes); and `class_smtpDeliver`'s
`email_mime_text(...)` call was translated faithfully to the module import and
so keeps its latent pre-existing bug (tracked in the backlog table).

**4.3 Revive the `-t` core suite.** ✅ *Done.* `src/tests/core.py` had three
py3 breakages that made `bitmessagemain.py -t` silently self-skip the whole
in-process suite (the `except ImportError` at `bitmessagemain.py:281` swallowed
it): `import Queue`, five `.itervalues()`, and — the one that still bit after
the first two were fixed — a py2 implicit-relative `from common import cleanup`
(now `from .common import cleanup`, matching the other `src/tests` modules).
Separately, the six `src/tests/mockbm/pybitmessage/` files that were committed
as mode-100755 text containing a path string are now real symlinks (mode
120000) to the modules they name; `compileall src/` is clean and the stale
`setup.cfg` lint-exclusion comment was corrected. `-t` now runs the verbose
`TestCore` suite and reports (4 ok / 1 skipped / 0 fail before the live-network
`test_connection`, which needs a reachable testnet peer, stalls in a sandbox).
The mockbm package is otherwise dormant — nothing on an active `sys.path`
imports it — so restoring the symlinks is inert for the test suites and only
un-breaks the kivy mock app. A 2-lens adversarial review found only the stale
comment. `core.py` has no other py2-isms; `apinotify_handler.py`'s bare
`from common` import is left as-is because it runs as a script.

**4.4 Retire `class_smtpServer`.** ✅ *Done — removed, not ported.* The SMTP
*server* (a local mail client submits Bitmessage via SMTP) was an opt-in
feature gated behind the `smtpd` config flag, off by default, and dead on
Python 3.12+ because it subclassed the removed `smtpd`/`asyncore`. Per the
"prefer deleting straddle code to porting it" and headless-first agreements it
was deleted: the 217-line `src/class_smtpServer.py`, the start hook in
`bitmessagemain.py`, and the `BROKEN_NOW` xfail machinery in the port-status
tracker (now empty — every module imports). This retires the last xfail, so the
suite is **377 passed, 0 xfailed**. The `class_smtpDeliver` *client* (SMTP
delivery of received messages, gated by `smtpdeliver`) is a separate feature
and was left in place. A 2-lens adversarial review found no dangling references.

**4.5 Tor track.** ✅ *Done, and it was the most productive item so far.*
SOCKS5 works against a real Tor with remote DNS; the `stem` plugin (never
executed under Python 3 before) launches its own Tor and publishes a v3 hidden
service. The two-node onion soak completed a full message + ack round trip.
A 13-agent audit of the tor/SOCKS/onion paths (5 findings confirmed
adversarially, 3 refuted) additionally fixed: `Proxy.proxy`/`onion_proxy`
assigned on the class, which replaced the property descriptor so validation
never ran and a `str` port killed the network thread; `getListeningIP`
ignoring `onionbindip` whenever `sockslisten` was on, so **every hidden-service
node was listening on all interfaces**; `stem.ProtocolError` escaping
`connect_plugin` (the `is_ok()` guard was unreachable) and wedging startup
through a `start_proxyconfig` that caught only `TypeError`; the plugin
publishing an address it then failed to record; and `checkIPAddress` minting
`=`-padded junk hostnames from attacker-controlled onionpeer payloads.
Live tests are opt-in (`PYBITMESSAGE_TEST_TOR=1`); everything else is pinned
by ordinary unit tests.

**4.6 Delete dead py2 artifacts.** ✅ *Done.* `src/pybitmessage` (a python2.7
`pkg_resources`+`execfile` shim) and `src/sslkeys/{cert,key}.pem` — a
self-signed certificate that expired in 2015, committed with its private key
and never loaded, because the anonymous `AECDH-AES256-SHA` suite uses no
certificate. The repo-root `pybitmessage` file is kept for now: `docs/conf.py`
still autodocs through the `pybitmessage.` prefix.

**4.7 SHA-1 signature sunset plan.** ✅ *Done* —
[sha1-signature-sunset.md](sha1-signature-sunset.md). No behavior change: this
client already signs with SHA-256, and the four-stage plan starts by measuring
how much SHA-1 traffic actually exists before anyone argues about dates.

## Tor: what it buys and how to set it up

Tor is not a nice-to-have here — it is the cheapest path to the **non-loopback
soak**, and it exercises three code paths that are currently only unit-tested:

- **SOCKS5** (`network/socks5.py`). Phase 2 fixed byte-level bugs (the domain
  length octet, remote DNS requests), but only against constructed buffers.
  No test has ever spoken to a real SOCKS server.
- **`.onion` addresses on the wire.** Phase 2 fixed an `addr` crash where
  `b32encode` output met `str` in `checkIPAddress` and wedged the connection.
  Also only unit-tested.
- **`plugins/proxyconfig_stem.py`** — never executed under Python 3 at all. It
  launches its own Tor, drives the control port, and creates ephemeral v3
  hidden services. `stem` is dormant upstream (last release 1.8.2, 2022) and is
  flagged in [06](06-dependencies-and-uv.md) as an at-risk dependency. It is
  also the only caller that passes `name=` to the plugin loader — the argument
  whose filter was broken until Phase 3 fixed it. The old CI carried a
  `# TODO: fix tor tests` with Tor disabled, so this has been unverified for
  years.

Why it solves the soak problem: two daemons on 127.0.0.1 fight the connection
dedup, the network-group Sybil defense, and the 20-second reaper — which is why
the Phase 2 loopback e2e never completed a full round trip. Two nodes reached
through distinct `.onion` addresses look like genuinely distinct peers, on a
real transport, without needing a second machine.

Setup on this host (Fedora/Nobara; Tor is **not** installed today):

```bash
sudo dnf install -y tor          # optional: nyx, for monitoring
uv sync --extra tor              # adds stem to the environment
```

Then either mode:

*Client-only, using the system Tor* — start `tor.service` (SocksPort 9050) and
in the sandbox `keys.dat` set `socksproxytype = SOCKS5`,
`sockshostname = 127.0.0.1`, `socksport = 9050`. Exercises outbound SOCKS5 and
dialing `.onion` peers.

*Own Tor instance plus hidden service* — set `socksproxytype = stem`. The
plugin launches Tor with its own control port, creates an ephemeral v3 onion
service, and writes `onionhostname` back into the config. Exercises the plugin,
inbound connections, and the hidden-service path.

For the soak: two `BITMESSAGE_HOME` sandboxes in stem mode, `[network]
dandelion = 0` (a 2-node graph black-holes stem-phase objects), one dialing the
other's `.onion` via `trustedpeer`, low difficulty for the test messages. Budget
real time — Tor bootstrap alone is 30–60 s per node.

## Backlog (deliberately deferred, with reasons)

| Item | Why deferred |
|---|---|
| `class_sqlThread`'s schema-migration ladder (~135–446) sits outside any `try` | Pre-existing and unchanged by Phase 6, but 6.6's own trigger analysis names a legacy `messages.dat` as the realistic cause. A failure there ends the SQL thread with no `os._exit(1)`, so the daemon boots, answers nothing from the database and ignores SIGTERM. Wrap it like the query loop. |
| `deleteandvacuume` is the one daemon-reachable post-`sql_ready` unguarded SQL path | `api.py` → `class_sqlThread`. If it raises, `sql_available` goes False with `objectProcessor` already past its 60 s backstop — the only route to a genuinely indefinite live-lock. |
| `-t` never removes the sandbox it mints | `/tmp` grows one profile per run. Harmless but untidy; `atexit` or an explicit teardown. |
| Windows is doubly broken | `paths.writeAtomically`'s `os.open(dir)` raises on every save there, but `singleinstance.py` already cannot start (`os.write` with a `str`). Fix together or keep deferring together — `pyproject.toml`'s "OS Independent" classifier is currently false either way. |
| ~~**`-t` has no sandbox and DELETES from the user's real profile**~~ | ✅ **Fixed in Phase 6.3.** This entry understated it by a category: `test_core.cleanup()` ran unconditionally and `os.remove`d `keys.dat`, `messages.dat`, `debug.log`, `knownnodes.dat`, `.api_started` and `unittest.lock` from `state.appdata`. Verified by seeding a profile with a real `privsigningkey` and running the documented command: `keys.dat` and `messages.dat` came back **gone**. `3a8abef` had fixed the peer cache only, and `bmconfigparser.save()` deletes its own `.bak` on success, so there was no sibling copy — Bitmessage private keys exist nowhere else. `-t` now takes its own `tempfile.mkdtemp()` when `BITMESSAGE_HOME` is unset (an explicit one is still honoured), and `cleanup()` independently refuses to delete from the default appdata folder. |
| **No automated test for either portable-mode branch** (`settings.py:628-680`) | This code has now broken **twice**, both times silently, and it moves the user's data: first a py2 `open(..., 'wb')` into `configparser.write()` (a hard `TypeError`, dead until the PyQt6 port made `settings.py` importable), then the fix for it deleted the config it had just written by repointing `state.appdata` before the `os.remove` calls. Both are fixed and the second is verified end-to-end by a standalone harness (`scratchpad/portable-mode-harness.py`) with a broken-version control — but three attempts to land that harness as a suite test failed for reasons unrelated to the bug (no `QApplication`, then the shared `qapp` fixture not being a `BitmessageQtApplication`), and a test that is red for the wrong reason is worse than a documented gap. It needs a fixture that supplies a real `BitmessageQtApplication` and redirects both `paths.lookupExeFolder()` and `state.appdata`. |
| Three `tests.core.TestCore` failures under `-t` | `test_version` (the daemon binds a random port; the test expects 8444), `test_knownnodes_pickle`, `test_insert_method_msgid`. **Confirmed pre-existing**, not inferred: run against a `git worktree` at pre-port `d21abde` they fail with byte-identical assertions (`b'/PyBitmessage:0.6.3.2/' != '/PyBitmessage:0.6.3.2/'`, `1 != 2`). They were unreachable before, because `-t` stalled on a live-network test long before it got to them; Phase 5 unblocked the runner, so they are newly *visible*, not newly broken. `test_version` is a plain Python-3 bytes/str leftover in the in-daemon harness. |
| `sys.excepthook` is installed by the test runner but not by the app | `src/tests/core.py` sets `keep_exc` for the duration of `-t`, which suppresses the PyQt6 slot-exception `qFatal`/SIGABRT. The shipped app gets a hook from `debug.py:68` — but only because `bitmessageqt/__init__.py` imports it, which is incidental rather than deliberate. A slot bug can therefore pass `-t` under one safety net and behave differently under another. Worth making the app's hook explicit in `bitmessageqt.init()`. |
| Tracked private keys in `src/bitmessagekivy/tests/sampleData/keys.dat` | Contains real WIF `privsigningkey`/`privencryptionkey` values. **Predates all of this work** (present in the initial commit), is upstream test-fixture data, and `bitmessagekivy` is out of scope — so removing it, rotating it, or rewriting history is a deliberate decision of its own. `keys.dat` is now gitignored so no *new* one can be committed. |
| `migrationwizard.py` — dead, and never worked | After the GUI port removed `__init__.py`'s unused import, nothing in the tree references `Ui_MigrationWizard`; even before, that import was its only reference, so the wizard was never reachable from the running app. It is also a sketch rather than a feature: the addresses page ignores its `addresses` argument, the GPU page asks a question with no control to answer it, and the conclusion page announces a migration it never performs. Ported and green (87 lines); deletion left as a separate call. |
| `__init__.py:2871`'s PoW progress indicator | `int(50 + 20 * (pendingUpload() / maxPendingUpload))` — Python 2's floor division pinned this to `{50, 70}`; Python 3 gives a smooth 50→70. An accepted behaviour change (a status string that touches nothing), recorded rather than reverted. `:2843` is *not* affected — `int()` wraps the whole expression there, so both Pythons agree exactly. |
| Four latent slot exceptions in `__init__.py` | Pre-existing and identical under PyQt4/Py2, found by *running* the slots: `playSound`'s `_theme_player` `AttributeError` when `notifierInit` returns early; `UnboundLocalError` in `on_action_InboxMessageForceHtml`/`on_action_InboxReply`/`on_context_menuSent` when the row is not yet in `inbox` (reachable — `displayNewInboxMessage` inserts the table row first); and two `False`-sentinel `AttributeError`s in `getCurrentSearchLine`/`handleKeyPress` believed unreachable. Now log-only rather than fatal, because `debug.py` installs a `sys.excepthook`. |
| `shared.py:140` `reloadBroadcastSendersForWhichImWatching()` | `encodeVarint(version) + encodeVarint(stream) + ripe` raises `TypeError: can't concat str to bytes` when `decodeAddress()` fails, because it returns `ripe` as **bytes on success but `''` (str) on failure** — so one undecodable address in `subscriptions` breaks the whole reload. Python 2 concatenated happily and built a silently wrong subscription key. A **daemon-side** Py3 surfacing of an older latent bug, reachable from the GUI on every subscribe/enable/disable and from `api.py`'s subscription methods. Found during the GUI port; not fixed there because it is daemon code. |
| PyQt4 → Qt6 GUI port | ✅ **Done** — see [phase-5-report.md](phase-5-report.md). |
| `.readthedocs.yml` + `docs/requirements.txt` | Still py2.7/py2-era Sphinx pins. Docs build is out of the daemon's critical path. |
| `packages/` (AppImage, snap, winebuild), `.buildbot/` | Describe py2 builds; only matters when we ship binaries again. |
| Kivy/Android stack | Its pins (kivy 2.1, Pillow 9.4, pydantic 1.10) support nothing above 3.10; excluded from the main lock by design. |
| EC layer on OpenSSL-3-deprecated APIs (`pyelliptic/openssl.py:150-303`) | Works on 3.5.7; dies on a `no-deprecated` build or OpenSSL 4. Needs an EVP_PKEY/OSSL_PARAM rewrite — a project of its own. |
| `cipher_algo` legacy ciphers; unchecked `EVP_CipherInit_ex` return | Latent, not on the default path. |
| `bitmessagecli.py` `imghdr` (removed in 3.13); `class_smtpDeliver` `map()[0]` | Peripheral tools, not the daemon. |

## Decisions already made (do not re-litigate without new information)

- **msgpack is a hard dependency.** The vendored `umsgpack` fallback had been
  broken since 3.10, and `setup.py` named a PyPI package that does not exist,
  so the fallback was never installable as written.
- **`defusedxml` is a hard dependency** — it is a security control on
  network-facing parsers, and the old fallback was a log warning.
- **`six` stays until Phase 4.2**, then goes entirely. Keeping the removal
  isolated makes a 38-file mechanical diff reviewable.
- **setuptools remains the build backend.** One flag-free C extension does not
  justify CMake or meson.
- **Entry-point extras markers (`module [extra]`) were dropped** —
  `importlib.metadata` ignores them, the PEP 621 validator rejects them, and
  the loader already skips plugins whose imports fail.
- **The container runs `-f` (foreground), not `-d`.** Detaching leaves the fork
  grandfather as PID 1, where default-disposition SIGTERM is ignored, so
  `docker stop` could only ever SIGKILL.
- **Lint runs from the locked dev group, not `uvx`** — a new bandit check
  should not redden a blocking gate with no repo change.
- **Python floor is 3.10** (`entry_points(group=...)`); development and CI
  target 3.14. On 3.10–3.13, OS-visible thread naming degrades to Python-side
  names only — accepted when `python_prctl` was dropped.
- **The `sect283r1` default-curve trap is pinned by a test, not fixed** — the
  curve default is wire-visible; changing it is a protocol decision.
- **SHA-1 signature acceptance stays** for network compatibility; the sunset is
  a documented plan (4.7), not a unilateral change.

## Traps worth knowing before you debug something for an hour

- **`ssl.SSLContext.wrap_socket()` detaches the socket you hand it.** On Python 3
  the original object's `fileno()` becomes `-1`, so any later raw `send`/`recv`
  on it raises `EBADF` — and `EBADF` is in `asyncore_pollchoose._DISCONNECTED`,
  so the vendored fork swallows it as an ordinary hangup and closes the
  connection with `close_reason` still `None`. Python 2's module-level wrapper
  left the original socket usable, so *any* code that wraps a socket and then
  keeps writing through the pre-wrap object is a silent Py2→Py3 regression. This
  is what killed every outbound `NODE_SSL` connection: `state_tls_init` wrapped
  while the cleartext verack was still in `write_buf`. Symptom to recognise:
  `closing, None` in the log a fraction of a second after a *successful* version
  exchange, and `knownnodes.dat` slowly rotting to nothing as every rating decays.
- **A `closing, <reason>` of `None` means asyncore closed it, not us** — nobody
  set a reason, so it came from `recv`/`send` hitting `_DISCONNECTED`. `False`
  is different again: that is a `Bootstrapper`'s initial value, so bootstrap
  connections legitimately log `closing, False`.
- **Qt 6 made `QCoreApplication.quit()` refusable.** It no longer exits the
  event loop; it posts a close event to every top-level window, and any window
  that ignores it cancels the shutdown. `MyForm.closeEvent` always calls
  `event.ignore()` (closing the main window can mean "hide to tray"), so
  `app.quit()` cancelled its own shutdown: the core tore down completely and the
  process then sat in the event loop forever. Use `app.exit(0)` for the Qt4/Qt5
  behaviour. Qt's own porting notes say exactly this.
- **A signal handler runs on the main thread at an arbitrary bytecode boundary,
  possibly inside a `logging` call holding the handler lock.** Anything the
  handler does that *waits for another thread which logs* deadlocks, and because
  logging locks are `RLock`s the handler's own log calls succeed, so the log
  looks healthy right up to the hang. `signal_handler` ran `doCleanShutdown()`
  inline, which waits for `objectProcessor` — and `objectProcessor` logs
  immediately before setting `state.shutdown = 2`. Dispatch shutdown to its own
  thread. Symptom: SIGTERM prints "Flushing inventory in memory out to disk" and
  never returns; only `SIGKILL` works.
- **The asyncore poller only re-reads a connection's `readable()`/`writable()`
  when it wakes**, and `connectionpool.loop()` gives it a 2 s timeout. A
  `ReceiveQueue` thread that changes connection state (drains `read_buf`, queues
  a write) cannot wake it, so each protocol step can cost a full 2 s and a whole
  handshake ~6–8 s. This is upstream behaviour, not a port regression — do not
  read it as a bug — but it is why a peer that gives up after a few seconds
  looks like "the network is broken".
- **`write_buf_empty()` is called in `tls.py` and defined nowhere** — in upstream
  too. The call sits inside a `try/except AttributeError`, so the guard it was
  meant to implement has never run in either Python. Pre-existing; left alone.
- **`-t` used to DELETE your real profile's `keys.dat` and `messages.dat`**, not
  merely write to it. Fixed in Phase 6.3: it now allocates its own
  `tempfile.mkdtemp()` when `BITMESSAGE_HOME` is unset and prints where, and
  `tests.common.cleanup()` refuses to delete from the default appdata folder
  regardless of caller. An explicit `BITMESSAGE_HOME` is still honoured exactly
  as before, so setting one to a throwaway directory remains the right habit —
  it is just no longer the only thing standing between `-t` and your keys.
- **`-t` is no longer Qt-free.** `src/tests/core.py:420` imports
  `bitmessageqt.tests` inside a `try/except ImportError`. That line is untouched
  by the GUI port, but it was *dead* while PyQt4 was uninstallable; adding the
  `qt` extra switched it on, so `bitmessagemain.py -t` now imports PyQt6 and the
  whole GUI package. It is still not a daemon-path violation (`test_core.run()` only runs under
  `state.testmode`), but a `QApplication` **is** created — `bitmessageqt.tests.main.TestApp`
  — so **`-t` can no longer be cited as evidence that the daemon loads no Qt;
  only `-f` proves that.** (An earlier version of this entry claimed no
  `QApplication` is created. The adversarial review disproved it by polling
  `QApplication.instance()` from inside a real `-t` process.)
- **Python's `.pyc` here is timestamp-based with 1-second mtime resolution.** A
  mutate → test → restore cycle that rewrites a file twice within one second,
  restoring a *same-size* file, keeps executing **stale bytecode**. This cost an
  hour during the GUI port: reference images were generated from a pre-fix
  module, and a "0 pixels differ" parity check appeared to confirm a fix while
  measuring the old code. Clear `__pycache__` (or set
  `PYTHONDONTWRITEBYTECODE=1`) before any differential or mutation measurement.
- **An exception inside a Qt virtual aborts the interpreter** (exit 134) unless a
  `sys.excepthook` is installed — and `debug.py:68` installs one, so in the app
  it is *silently swallowed* and logged instead. Importing a `bitmessageqt`
  submodule directly does **not** install it. Both defaults are wrong for tests;
  `src/bitmessageqt/tests/conftest.py` installs a hook that records and fails.
- `bitmessagemain -d` SIGTERMs its foreground ancestors as the daemonize
  ready-protocol, so the launching shell sees **exit 143 on a healthy start** —
  not a hang or a timeout. Use `-f` when you want a supervisable process.
- `pgrep -x PyBitmessage` matches **every** daemon on the host, including other
  people's sandboxes. Check the specific PID from `<BITMESSAGE_HOME>/singleton.lock`
  with `kill -0`, or you will read someone else's daemon as your own failure to
  shut down.
- `-d -t` self-stops roughly 30 s after `last_api_response`.
- Kill test daemons via the PID in `<BITMESSAGE_HOME>/singleton.lock`; a
  `Popen` handle refers to the launcher that already exited.
- Never delete a sandbox `BITMESSAGE_HOME` while its daemon is alive — its
  shutdown writes fail and you get a stray process.
- `pgrep -f bitmessagemain` matches your own wrapper shells. Match the comm
  name `PyBitmessage`, or use `pgrep -x`.
- ECDSA signatures and ECIES blobs are not reproducible (random nonce and
  ephemeral key), so golden vectors for them are verify/decrypt-only.
- Two loopback nodes need an asymmetric topology (one dials via `trustedpeer`,
  the other only listens) **and** `[network] dandelion = 0` to exchange objects.
- TLS "handshake fail" INFO lines are benign `WANT_READ`/`WANT_WRITE` retries.
- **A peer's `rating` in `knownnodes.dat` is not a connectivity signal.**
  `increaseRating` runs once, at `fullyEstablished`, only for outbound
  connections whose host `_host_is_global()` accepts, and only for peers
  already present in `knownNodes` — and the file is written at shutdown or by
  `singleCleaner`'s 300 s cycle, so a `timeout`-killed daemon may persist
  nothing. Three onion peers fully established and exchanged 1655 inventory
  items while exactly one of them ended up with a non-zero rating; reading
  the file made it look like nothing had connected. To prove a connection
  really established, grep `debug.log` at DEBUG for `Requesting %i objects`
  — that line comes from `downloadthread`, which iterates
  `pool.establishedConnections()` — or for `TLS handshake success`.
