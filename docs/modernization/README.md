# PyBitmessage Modernization — Analysis & Documentation

This directory is the analysis and design documentation produced to plan the
**Python 2 → Python 3.14 upgrade**, the **security/stability hardening**, and the
**build-tooling move to `uv`**. It is *analysis and documentation only* — no
application logic was changed to produce it.

Everything here was verified against **Python 3.14.6 / OpenSSL 3.5.7 on Linux**
(2026-08-12). Claims are cited as `file:line`; items marked **CONFIRMED** were
verified by running code on the target interpreter.

## Start here

**[PLAN.md](PLAN.md)** — the living working plan: goals, current state, the next
phase's tasks, validation commands, decisions already made, and the traps that
cost an hour each. **Read this first if you are picking the work up.**

**[00 — Executive Summary](00-executive-summary.md)** — the honest state of the
codebase *as first analyzed*, the ten highest risks in one ranked table, a
five-phase upgrade roadmap, and what to regression-test first.

## The one-paragraph version

The port is about half done. **All source byte-compiles under 3.14** and the
**crypto stack works end-to-end** on OpenSSL 3.5.7 — at analysis time the app
**could not start**: `configparser.SafeConfigParser` (removed in 3.12) broke the
import graph at `src/bmconfigparser.py:18`, and `src/depends.py:445`
*deliberately* called `sys.exit()` on any Python 3 (with status 0, which is why
CI looked green). Both are fixed — the daemon now boots and shuts down cleanly
on 3.14 (see the [Phase 0 Report](phase-0-report.md)). Beyond that, the
*receive* path is partly ported
but the *send* path, message codecs, ACK validation, TLS, SOCKS/Tor, and UPnP
have never executed under Py3 and each hits a first-call `TypeError`. The Qt GUI
is **PyQt4** — a separate, project-sized port; the headless daemon can ship
Python-3-only first, in weeks.

## Contents

| Doc | What it covers |
|-----|----------------|
| [00 — Executive Summary](00-executive-summary.md) | State of the codebase, top-10 risks, phased roadmap, test priorities |
| [01 — Architecture & Core Logic](01-architecture.md) | Boot sequence, thread/queue model, storage, config, send/receive data flow |
| [02 — Cryptography](02-cryptography.md) | pyelliptic/OpenSSL ctypes stack, address crypto, RNG, PoW, OpenSSL-3 risk (+ runtime addendum) |
| [03 — Networking](03-networking.md) | Vendored asyncore fork, connection lifecycle, wire handlers, TLS, Tor/SOCKS, UPnP |
| [04 — Protocol & Message Handling](04-protocol-and-api.md) | Wire primitives, object processing, msgpack codecs, message types, RPC/API, SMTP/CLI |
| [05 — Python 3 Migration](05-python3-migration.md) | Full Py2→3.14 incompatibility catalog + prioritized remediation roadmap |
| [06 — Dependencies & uv](06-dependencies-and-uv.md) | Dependency inventory, per-package 3.14 assessment, C extension, concrete `pyproject.toml` + `uv` migration |
| [07 — Security Analysis](07-security-analysis.md) | Bandit/Semgrep/pip-audit results + source review, ranked findings, tool setup |
| [Phase 0 Report](phase-0-report.md) | **Executed 2026-08-12**: boot fixes landed + 7 additional bugs found by the verification workflow; daemon boots and shuts down cleanly on 3.14 |
| [Phase 1 Report](phase-1-report.md) | **Executed 2026-08-12**: PoW targets restored to exact py2 integer math (golden vectors first), EVP_MD_CTX leak fixed, pyelliptic moved off deprecated/GF2m coordinate bindings, crypto failure modes hardened |
| [Phase 2 Report](phase-2-report.md) | **Executed 2026-08-12**: the wire/TLS/codec bytes sweep (golden vectors first) — byte-literal commands, inventory-hash typing, the TLS purpose swap, SOCKS/UPnP/knownnodes fixes; two real nodes handshake over TLS 1.2; message send→receive proven by a deterministic round-trip |
| [Phase 3 Report](phase-3-report.md) | **Executed 2026-08-12**: dependencies, packaging and `uv` — PEP 621 `pyproject.toml` + committed `uv.lock`, `pkg_resources` → `importlib.metadata`, `python_prctl`/vendored-umsgpack/tox/stdeb retired, CI and the container rebuilt on Python 3.14; review found the JSON-RPC API was broken by the `jsonrpclib-pelix` swap |

## Companion deliverables (outside this directory)

- **Regression test suite:** [`tests/`](../../tests/) — a two-tier characterization
  harness (see [`tests/README.md`](../../tests/README.md)). Baseline on 3.14.6
  after Phase 3: **290 passed, 1 xfailed** (Phase 2: 257/2; Phase 1: 187/2;
  Phase 0: 111/2; pre-Phase-0: 80/21; every xfail is a documented
  stdlib-removal breakage that flips to XPASS as the port fixes it). Phase 1
  added the consensus golden-vector and crypto KAT suites; Phase 2 added the
  wire/codec golden vectors, the network wire path guards, the TLS handshake
  test, and the deterministic message round-trip; Phase 3 added the plugin
  loader, thread-naming, packaging/checkdeps, API-marshalling and
  foreground-shutdown suites.

## How this was produced

A multi-agent analysis fanned out seven independent specialists (architecture,
networking, crypto, protocol, Py2→3, security, dependencies) over the source
tree, each verifying claims by running code on Python 3.14.6, followed by a
synthesis pass. The lead separately verified the crypto round-trips, the import
breakage map, the C-extension build, and ran the security scanners
(Bandit 1.9.4, Semgrep, pip-audit) via `uvx`.

## Ground rules for the port (from this analysis)

1. **Fix `bmconfigparser` and the `depends.py` PY3 gate first** — nothing imports
   or boots until both are done, and together they are a same-day change.
2. **Write the regression tests before touching crypto/protocol/networking.**
   The dangerous failures here are *silent*: consensus-divergent PoW targets and
   byte-invalid wire objects that pass local checks but every peer rejects.
   `tests/` already covers the green-now surface and tracks the rest.
3. **Ship headless-first.** The daemon + API + curses path is reachable in weeks;
   the PyQt4→Qt6 GUI port is an independent, parallel workstream.
4. **Prefer deleting straddle code to porting it** — drop `six`, the vendored
   `umsgpack` fallback, `python_prctl` (3.14 names threads natively), and the
   dead `ssl.wrap_socket` branch as their own reviewable cleanup phase.
