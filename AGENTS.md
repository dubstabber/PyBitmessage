# AGENTS.md

Guidance for AI agents (and humans) working in this repository. Keep it short and
high-signal — it loads every session. Deep detail lives in the files this points
to. `CLAUDE.md` imports this file.

## What this is

PyBitmessage is a **headless P2P messaging daemon** (the Bitmessage protocol:
encrypted, decentralized, metadata-minimizing) running on **Python 3.14**. It
ships with an optional **Qt GUI** (`src/bitmessageqt/`, PyQt6 since Phase 5)
and a **curses** UI. Proof-of-work is a vendored C extension (`src/bitmsghash`);
networking is a vendored `asyncore` fork (`src/network`); crypto is a `ctypes`
binding to OpenSSL (`src/pyelliptic`).

The repo is in a **Python 2 → 3.14 modernization** (plus security hardening and a
move to `uv`). Phases 0–5 are complete. **Read `docs/modernization/PLAN.md`
first** — it is the living plan: goals, current state, decisions already made
(do not re-litigate), and the traps that cost an hour each.

## Why correctness here is unusual

- **Correctness is on the wire.** The node must produce and accept
  *byte-identical* protocol objects and *consensus-identical* proof-of-work.
  Peers silently reject byte-invalid objects that pass every local check. **A
  crash is cheap; silent divergence from the network is not.** Treat any change
  to serialization, PoW, or crypto as consensus-critical.
- **Headless-first.** The daemon must run with nothing consuming the UI queue.
  The GUI is an *independent track that never blocks the daemon*.

## How to work here

Tooling is **`uv`, not `pip`** (a lockfile-driven env; `setup.py` builds only the
C extension). Common commands:

```bash
uv sync --group dev --extra qt              # env from uv.lock (+ --extra json / tor)
uv run pytest tests/                        # regression suite — expect 680 passed, 4 skipped
QT_QPA_PLATFORM=offscreen uv run pytest src/bitmessageqt/tests/   # GUI suite — 105 passed
uv run pytest tests/ -m 'not slow'          # skip tests that start a real daemon
PYBITMESSAGE_TEST_TOR=1 uv run pytest tests/ -m tor   # opt-in live-Tor tests (need tor + --extra tor)

uv run flake8 src && uv run pycodestyle src # blocking lint
uv run bandit -r -q -s B101,B411,B413,B608 \
  -x '*/bitmessageqt/*,*/tests/*' src                        # blocking
uv run pylint --exit-zero src               # advisory

BITMESSAGE_HOME=$(mktemp -d)/ uv run python src/bitmessagemain.py -t   # boot + self-test
#   ^ -t deletes keys.dat/messages.dat from wherever it runs. Since Phase 6.3
#     it refuses to touch the *default* profile and mints its own temp dir when
#     BITMESSAGE_HOME is unset, but naming a throwaway one is still the habit.
uv run python src/bitmessagemain.py -f      # foreground daemon (SIGTERM stops it)
uv run python checkdeps.py                  # dependency + C++ toolchain check
uv build                                    # sdist + wheel (compiles bitmsghash)
```

Code style is enforced by the linters above — do not hand-police it here. Match
the surrounding code's idioms. Python floor is 3.10; develop/CI on 3.14.

## Testing discipline — test-first, flavored by the change

**Default to test-first.** Do not implement, then backfill tests. Writing the
test after tends to encode *what the code does* rather than *what is correct*, and
this project's worst failures are silent and consensus-divergent — exactly what a
tests-after habit misses. Every modernization phase caught real bugs by writing
tests first, including bugs in that phase's own new tests. Choose the flavor:

1. **New feature / bug fix / behavior change → classic TDD.** Write a failing
   test that pins the intended behavior (red), implement (green), refactor. The
   test names the contract before the code exists.
2. **Porting or refactoring existing behavior → characterization-first.** Capture
   the current, *verified-correct* behavior as a test that passes now, *then*
   change the code; the test must stay green before and after. It is a safety net
   for behavior you are preserving, not a red-green cycle.
3. **Byte-exact / consensus-critical code (wire objects, PoW, crypto) →
   golden-vector-first, non-negotiable.** Freeze known-good byte vectors before
   touching the code; they must match byte-for-byte after. Note: ECDSA signatures
   and ECIES blobs are not reproducible (random nonce / ephemeral key), so their
   golden vectors are verify/decrypt-only.

New tests live in `tests/` (the characterization/regression harness — see
`tests/README.md` for its two tiers). Keep tests deterministic and driveable
without installing the package.

## Non-negotiables

- **Never change bytes that go on the wire or feed PoW without a golden vector**
  proving byte-for-byte parity.
- **Headless-first:** no GUI dependency in daemon paths; nothing may block a
  daemon thread.
- **Frequent, granular commits**, each a reviewable snapshot with its rationale.
- **Prefer deleting straddle/dead code to porting it.**
- **Close substantive work with an adversarial review** — a subagent workflow
  over the diff (lens finders → skeptics that must try to refute each finding).
  It has caught real defects in every phase, including in freshly written tests.

## Where to look next (read on demand)

- `docs/modernization/PLAN.md` — **read first**: roadmap, current state,
  validation commands, decisions not to re-litigate, and the full traps list.
- `tests/README.md` — the two-tier characterization harness and how xfails flip.
- `docs/modernization/gui-port-plan.md` — the PyQt4→PyQt6 **and** Python-2→3 GUI
  port, run via the `build-with-agent-team` skill (`.claude/skills/`).
- `docs/modernization/0*.md` — the original architecture/crypto/networking/
  protocol/security analysis; `phase-*-report.md` — what each phase did.

## Traps that bite hardest (full list in PLAN.md)

- `bitmessagemain.py -d` SIGTERMs its foreground ancestors as its ready-protocol,
  so the launching shell sees **exit 143 on a healthy start** — not a failure.
  Use `-f` for anything supervised (the container does).
- Kill test daemons via the PID in `<BITMESSAGE_HOME>/singleton.lock`; a `Popen`
  handle refers to the launcher that already exited. `pgrep -f bitmessagemain`
  also matches your wrapper shells — use `pgrep -x PyBitmessage`.
- `pathmagic` chdirs to `src/` on import, so relative paths resolve there.
- Never delete a sandbox `BITMESSAGE_HOME` while its daemon is alive.
