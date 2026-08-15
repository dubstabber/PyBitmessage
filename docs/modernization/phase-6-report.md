# Phase 6 report — survive a hostile peer, a hostile disk, and a supervisor

> History, not plan. What Phase 6 actually did, what its adversarial review
> found, and what it left behind. The plan it was built to is
> [phase-6-plan.md](phase-6-plan.md).
>
> Completed 2026-08-15. Suite **509 → 680 passed, 4 skipped**; GUI 105.
> `flake8`, `pycodestyle` and `bandit` clean throughout.

## What Phase 6 was

Phases 0–5 made the node *correct* — byte-identical on the wire,
consensus-identical PoW, a GUI that runs, a build that locks. Phase 6 made it
*survivable*. Every item had the same shape: the node did the right thing on
the happy path and died quietly on the unhappy one, with no log line, no
non-zero exit and no recovery.

It was scoped by a **35-agent audit** (6 lens finders → 2 adversarial skeptics
per finding) and closed by a **40-agent review** of its own diff (7 lenses → 2
skeptics per finding). Both are described below, because in both cases the
most valuable output was a *refutation*.

## The audit's most useful result was negative

The item everyone expected to lead the phase — migrating the vendored
`pyelliptic` ctypes layer off the OpenSSL-3-deprecated EC API — was **refuted
as present-day work**. 19 of the 31 EC symbols the wrapper binds are deprecated
in OpenSSL 3.0 and 15 are on live ECDSA/ECIES paths, but every shipping
libcrypto still exports symbols deprecated back in 0.9.8, no mainstream distro
builds `--no-deprecated`, and OpenSSL 4.0 has no announced date.

So the migration stays deferred (the staged plan is
[phase-6-plan.md](phase-6-plan.md) §6.13) and Phase 6 took the cheap part
instead: a loader that **names the missing symbol** rather than telling the
user to install software they already have, and a tripwire test over all 31
symbols so the day one disappears the suite says which.

## What landed

| Item | Defect | Measured before → after |
|---|---|---|
| 6.1 | `decode_payload_content` looped on an attacker's 64-bit array count | hostile 93-byte pre-handshake `version`: never returns, RSS climbing → **0.207 ms, 0 MB** |
| 6.2 | No `threading.excepthook`; both hooks logged to the root logger, which has no file handler | no thread traceback ever reached `debug.log` → full traceback on disk |
| 6.3 | `-t` **deleted** `keys.dat` and `messages.dat` from the live profile | seeded `privsigningkey` destroyed → survives byte-identical |
| 6.4 | onionpeer port was an unvalidated varint; `OverflowError` is not an `OSError` | one relayed object permanently killed the network thread → contained |
| 6.5 | `apivariant = json` never started: `allow_none` is not a jsonrpclib kwarg | no API at all → live daemon answers `clientStatus` |
| 6.6 | `fetchall()` outside the try; callers blocked forever under `sql_lock` | four ignored SIGTERMs, SIGKILL required → exit 1 with a CRITICAL naming the statement |
| 6.7 | Ten `os._exit(0)` on error paths; no `busy_timeout` | `Restart=on-failure` read a fatal DB error as an intentional stop → exit 1, 30 s lock patience |
| 6.8 | Umask only in `daemonize()` and first-run; `.bak` written 0644 with the WIF keys | dir 755, `keys.dat` 644, `messages.dat` 644 → all 0600/0700, atomic and fsynced |
| 6.9 | No handler timeout; two `time.sleep(2)` on the single serve thread | 5 bad-credential requests = 20.01 s → **0.01 s**; indefinite wedge → bounded |
| 6.10 | `singleCleaner`/`addrthread`/`announcethread` unguarded; `discoveredPeers` unbounded | one exception ended housekeeping with GC left off → survives, GC re-enabled, 1000-entry cap |
| 6.11 | Curses UI could not start in any configuration | `-c` hung to SIGKILL at 30 s → exit 2 in under a second |
| 6.12 | Loader discarded every candidate's exception | "You must install it" on a working machine → names `EC_KEY_new_by_curve_name` |

Two of these deserve singling out because they were **shipped broken**, not
merely fragile: `apivariant = json` had never once bound a socket since Phase
4.8 introduced the regression, and `-t` — the smoke-test command `PLAN.md`
itself documented — destroyed private keys that exist nowhere else.

## What the closing review found

15 confirmed findings. **No wire-acceptance or consensus finding**: the
reviewer re-derived a differential decode of every live pattern and found
`beffc57` and HEAD byte-identical, including a 1000-entry `addr` and a 50000-
vector `inv` at 1.6 MB. 6.1's "rejects nothing legal" claim holds.

Everything real was operational, and **five were regressions Phase 6 itself
introduced**:

1. **`paths.writeAtomically` raised after the write had already succeeded.**
   The directory fsync was unguarded; on a profile directory that is writable
   but not readable it raises `PermissionError` where the pre-6.8 plain
   `open()` succeeded. It escaped through `saveKnownNodes()` into
   `doCleanShutdown()`, killed the shutdown thread before `os._exit()`, and
   produced a daemon that ignored four SIGTERMs. **A durability improvement
   reintroduced this project's signature failure.**
2. **`doCleanShutdown` had no exception handling at all** — the reason (1) was
   fatal rather than noisy. Pre-existing; Phase 6 added two new ways in.
3. **6.3's `cleanup()` guard was a no-op in every real `-t` run.** It compared
   against `lookupAppdataFolder()`, which returns `$BITMESSAGE_HOME` verbatim
   — and 6.3's own redirect *sets* that variable, so every sandbox looked
   exactly like the default profile. It left a `keys.dat` with a generated
   private key in `/tmp` after every run.
4. **6.9's throttle ran before authentication and keys on the peer address.**
   The API binds loopback, so every local process shares one key: a cron job
   with a stale password locked the operator out of their own daemon.
5. **6.7's `busy_timeout` × 3 attempts (~92 s) exceeded the `TimeoutStopSec=90`
   shipped in the same commit.**

All seven confirmed defects (those five plus the `_decode_msg` `payloadLength`
omission and a symlink-following `chmod`) are fixed in `ddb3972`.

## Test quality — the recurring lesson

**Nine tests in this phase would have shipped useless**, and every one was
caught before or during review. They are listed because the pattern is the
point, not the individual bugs:

| Test | Why it proved nothing |
|---|---|
| `-t` end-to-end (6.3) | a `dirname` off-by-one aimed the subprocess at a directory the sentinel was not in — it passed *before* the fix existed |
| `connectionpool.loop` containment (6.4) | passed only because an earlier test in the file set `knownNodesActual` as a side effect; failed under `-k` |
| `singleCleaner` guard (6.10) | `caplog` cannot see the `default` logger (`propagate: 0`), so it reported "nothing was logged" while the traceback was on stderr |
| `discoveredPeers` race (6.10) | reaped with an expiry that emptied the dict every pass, so there was never a populated iteration to race; passed with the lock removed |
| umask (6.8) | called the function it was pinning; then, once fixed, still passed because a subprocess **inherits** the parent umask and another test had already imported `bitmessagemain` into the pytest process |
| API serialisation (6.9) | ~2800× loose budget; a restored `time.sleep(2)` still passed |
| `cleanup` on a sandbox (6.3) | asserted a true statement about the one arrangement `-t` never produces |
| mutation checks ×2 | one failed at `startBootstrappers` rather than the code under test; one had a shell-quoting bug so the mutation never applied |

Two operational lessons generalise:

- **Module-global state leaked between tests three times** (the sqlite queues,
  `api._auth_failures`, `state.discoveredPeers`). Each passed alone and failed
  in a full run. The third was fixed globally with an autouse fixture in
  `tests/conftest.py`.
- **Importing a daemon module inside a test** pulls in `debug`, whose
  import-time `configureLogging()` calls `dictConfig` — which *resets handlers*
  on every logger it configures, silently removing a capture handler a fixture
  just added. Import at module scope.

## Two claims this phase disproved

`PLAN.md` is load-bearing — it is the first file every session reads — so a
false claim in it is a defect. Phase 6 corrected two:

- **"the API surface under both apivariants" is verified working.** It was not.
  `apivariant = json` had never started.
- **`-t` "writes" `keys.dat` and `messages.dat` to the live profile.** It
  *deleted* them.

And it re-introduced a third — the suite counts went stale again across eleven
commits, the exact defect the phase's first commit had fixed. Corrected in
`ddb3972`; worth a habit rather than a fix.

## Carried forward

| Item | Why |
|---|---|
| `class_sqlThread`'s schema-migration ladder (~lines 135–446) sits outside any `try` | Pre-existing and unchanged, but 6.6's own trigger analysis names a legacy `messages.dat` as the realistic cause. A failure there ends the thread with no `os._exit(1)`. |
| `deleteandvacuume` is the one daemon-reachable post-`sql_ready` unguarded SQL path | If it raises, `sql_available` goes False with `objectProcessor` past its 60 s backstop — the only route to a genuinely indefinite live-lock. |
| `-t` never removes the sandbox it mints | `/tmp` grows one profile per run. Harmless but untidy. |
| Windows | `writeAtomically`'s `os.open(dir)` would raise on every save, but `singleinstance.py` already cannot start there (`os.write` with a `str`). Fix together or keep deferring together; `pyproject.toml`'s "OS Independent" classifier is currently false. |
| The EC layer off OpenSSL-3-deprecated APIs | Deferred with evidence, twice. Staged plan in [phase-6-plan.md](phase-6-plan.md) §6.13. |
| Everything already in `PLAN.md`'s backlog | Portable-mode test coverage, `shared.py:140`, `migrationwizard.py`, the tracked kivy `keys.dat`, `.readthedocs.yml`. Untouched and not claimed. |
