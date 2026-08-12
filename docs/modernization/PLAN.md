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
> Last updated: 2026-08-12, during Phase 4.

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

## Current state (Phase 4 in progress)

Phases 0 (boot), 1 (crypto/PoW), 2 (wire/TLS/codec) and 3 (dependencies,
packaging, uv) are complete and committed. Phase 4 is underway: 4.1, 4.5, 4.6
and 4.7 are done. Regression suite: **352 passed, 1 xfailed** (plus 5 opt-in
Tor tests and 2 slow daemon tests) on Python 3.14.6 / OpenSSL 3.5.7.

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
lockfile, CI, and the container image; the API surface under both apivariants;
SOCKS5 against a real Tor with remote DNS; the `stem` plugin publishing and
persisting a v3 hidden service; end-to-end message + ack delivery between
nodes.

**Not yet proven:** SMTP delivery; the GUI; long-duration stability (the soak
was minutes, not days).

**The one remaining xfail** is `class_smtpServer` — stdlib `asyncore`/`smtpd`
were removed in 3.12. It is a config-gated optional feature.

## Validation commands

```bash
uv sync --group dev                 # environment from uv.lock (+ --extra json)
uv run pytest tests/                # regression suite (352 passed, 1 xfailed)
uv run pytest tests/ -m 'not slow'  # skip the tests that start a real daemon
PYBITMESSAGE_TEST_TOR=1 uv run pytest tests/ -m tor   # needs tor + the tor extra
uv run python checkdeps.py          # dependency + C++ toolchain check
uv build                            # sdist + wheel (compiles bitmsghash)

uv run python src/bitmessagemain.py -t   # boot, self-test, clean exit
uv run python src/bitmessagemain.py -f   # foreground daemon (SIGTERM stops it)

uv run flake8 src && uv run pycodestyle src   # blocking lint
uv run bandit -r -q -s B101,B411,B413,B608 \
  -x '*/bitmessagecurses/*,*/bitmessageqt/*,*/tests/*' src
uv run pylint --exit-zero src                 # advisory

podman build -t pybm . && podman run -d --name pybm pybm && podman stop pybm
```

## Phase 4 — API hardening, py2 removal, real-network proof

Each item is commit-sized and independently verifiable. **4.1, 4.5, 4.6 and
4.7 are done**; 4.2, 4.3 and 4.4 remain.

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

**4.8 Work through the API sweep backlog (new).** A 15-agent sweep drove all
51 API methods against live daemons: 58 methods verified working, 10 defects
confirmed and fixed (see the commits), and **31 further findings** recorded
that are worth fixing in roughly this order. They are all reproducible with
the harness pattern in `tests/regression/test_api_hardening.py`.

*Node-damaging or hangs:* `joinChan` with a v2 address never returns and the
daemon stops answering entirely; `getAllInboxMessages` blocked ~12 minutes on
an inbox row whose msgid is TEXT rather than BLOB; `disseminatePubkey` inserts
objects with a wrong stream number (161) and PoW the network rejects, and
accepts empty/1-byte payloads it then announces.

*Round-trip breaks:* ids from `getAllInboxMessageIds` are not accepted by
`getInboxMessageById`/`trashMessage` (hex of a str vs a blob), so trashing
silently does nothing.

*Contract and validation:* the wrong-arity handler is dead code under the
legacy variant (`func.__code__` inspects the json wrapper, whose
`co_argcount` is 0), and the two variants disagree; `deleteAddress` and
`deleteSubscription` report success for addresses they never had;
`leaveChan` always reports "not a chan address" for unknown addresses;
`createDeterministicAddresses` raises a raw `TypeError` on a str count, and
`createRandomAddress` turns a str difficulty into `noncetrialsperbyte =
2222222222` (string repetition); `getInboxMessageById` returning `None`
becomes an xmlrpc marshalling error because the server is built without
`allow_none`; several handlers leak raw py3 `TypeError` text as
"Unexpected API Failure" instead of the documented error 28.

*Not covered by tests:* `src/tests/test_api.py` still self-skips with
"Module is not ported to python3", which is why none of this was caught —
fold it into 4.3.

<details><summary>Full finding list</summary>
The complete sweep output (with exact calls and responses) is in the workflow
result; the highlights above are ordered by severity. Nothing in this list is
a regression introduced by the port except where noted — most are upstream
defects that only became visible once the API could be driven at all.
</details>

**4.2 Drop `six` and every PY2 branch** (38 files; heaviest is
`six.moves.queue` in 14 files). Mechanical, so it lands as its own reviewable
commit series. Most of it is a whole-line import rewrite
(`six.moves.queue` → `queue`, `six.moves.configparser` → `configparser`,
`six.moves.reprlib` → `reprlib`, the urllib/http/xmlrpc moves, `range`), but
four things need a human: `six.iteritems`/`itervalues` calls that span lines
(`api.py`, `bitmessageqt/`), the `@six.add_metaclass` decorator on
`APIError`, the two `six.PY2` branches in `l10n.py`, and the
`six.assertRegex(self, ...)` shims in `src/tests/`. A naive regex pass gets
the first group right and quietly corrupts the rest — do the four by hand.
*Acceptance:* `grep -rn "six\|PY2" src/` is empty except in comments; suite
green; daemon boots.

**4.3 Fix `src/tests/core.py`** py2-isms (`import Queue`, `itervalues`) and the
mockbm materialized symlinks. Today the in-process core suite silently
self-skips under `-t`, so `bitmessagemain.py -t` proves less than it appears to.
*Acceptance:* `-t` actually runs the core suite and reports its result.

**4.4 Decide `class_smtpServer`** — port to `aiosmtpd` or remove the feature.
This retires the last xfail either way.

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
| PyQt4 → Qt6 GUI port (34 files) | Independent track, weeks of work, never blocks the daemon. Best candidate for a parallel agent team (clean per-dialog file ownership + one shared Qt-idiom contract). |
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

- `bitmessagemain -d` SIGTERMs its foreground ancestors as the daemonize
  ready-protocol, so the launching shell sees **exit 143 on a healthy start** —
  not a hang or a timeout. Use `-f` when you want a supervisable process.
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
