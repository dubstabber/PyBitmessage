# Phase 0 Report — Daemon Imports and Boots on Python 3.14

> Executed 2026-08-12 against Python 3.14.6 / OpenSSL 3.5.7 (Linux).
> Scope per [00 — Executive Summary](00-executive-summary.md) Phase 0.
> Every fix below was verified at runtime; the whole batch was then
> adversarially reviewed by a 19-agent verification workflow whose confirmed
> findings were fixed in the same batch.

## Outcome

- **Full-module import sweep: 95 modules import cleanly, 0 unexpected
  failures** (`class_smtpServer` remains expected-broken: stdlib
  `asyncore`/`smtpd` removed; it is config-gated and never imported at boot).
- **Regression suite: 111 passed, 2 xfailed** (was 80 passed / 21 xfailed).
  20 tracked breakages flipped to XPASS and were promoted to hard guards;
  7 new `BMConfigParser` parity tests added.
- **Boot: `bitmessagemain.py -t` (foreground) and `-d -t` (daemonized) both
  boot all threads and shut down cleanly, exit 0, no errors logged.**
- `bitmsghash.so` builds with `make -C src/bitmsghash` (deprecation warnings
  only).

## Planned fixes applied (from the analysis roadmap)

| File | Fix |
|------|-----|
| `src/bmconfigparser.py` | `SafeConfigParser` → `configparser.ConfigParser` alias |
| `src/bitmessageqt/settings.py` | `import configparser as ConfigParser`; `ConfigParser.ConfigParser.get` |
| `src/depends.py` | Deleted the `six.PY3 → sys.exit()` gate; minimum is now Python ≥ 3.6 (module-level and in `check_dependencies`); dropped unused `six` import |
| `src/helper_startup.py` | `distutils.version.StrictVersion` → tuple compare of `platform.version()` |
| `src/shutdown.py` | `isAlive()` → `is_alive()`, `currentThread()` → `current_thread()` |
| `src/class_smtpServer.py` | `isAlive()` → `is_alive()` (module still gated; Phase 3/4 decides aiosmtpd vs removal) |
| `src/storage/storage.py` | `collections.abc.MutableMapping` tried first |
| `src/storage/sqlite.py` | `list(self._inventory.keys())` (py3 views don't slice) |

## New blockers found and fixed (not in the original analysis)

| File | Bug | Effect before fix |
|------|-----|-------------------|
| `src/depends.py:218` | `sqlite3.version` **removed in Python 3.14** | `check_sqlite` raised at every boot → dependency check failed → `sys.exit` |
| `src/bitmessagemain.py:324` | `open(os.devnull, 'a+', 0)` — unbuffered text mode is a `ValueError` on py3 | **Every `-d` boot crashed the final child and left the grandparent + parent hung forever** in their ready-wait loops |
| `src/bmconfigparser.py` | py3 `ConfigParser` defaults are stricter than py2: `strict=True` (duplicate sections/options → boot abort), no inline `;` comment stripping (values silently corrupt), locale-dependent encoding (py2-written keys.dat with raw bytes → `UnicodeDecodeError` at boot; `save()` could truncate-then-crash) | Fixed with `strict=False`, `inline_comment_prefixes=(';',)`, UTF-8 read with byte-transparent latin-1 fallback, UTF-8 `save()` |
| `src/network/knownnodes.py:265` | `del` while iterating a live `.keys()` view in `cleanupKnownNodes` | `RuntimeError` ~10 min after every boot, silently swallowed by caller; at most one node expired per 5-min cycle and `saveKnownNodes()` never ran |
| `src/class_singleCleaner.py:137` | `del` while lazily iterating an `.items()` generator (discoveredPeers reaper) | Uncaught `RuntimeError` **killed the singleCleaner thread for the session** (no inventory flush, resends, or cleanup) once any LAN-announced peer expired |
| `src/shared.py:182` | `'fuseblk' in fstype` where `fstype` is bytes | `TypeError` swallowed by bare `except`; spurious ERROR log every boot; fuseblk exemption dead |
| `tests/conftest.py` | No appdata sandbox | Importing `debug`/`api` in tests **created or migrated the user's real `~/.config/PyBitmessage/keys.dat`**; now sandboxed via `BITMESSAGE_HOME` tempdir |

## Known-latent items deliberately left (tracked, out of Phase 0 scope)

- `plugins/plugin.py` imports `pkg_resources` on the boot path (deprecation
  warning each boot; fails soft to `get_plugin = None` if missing) — Phase 3
  ports it to `importlib.metadata`.
- `src/threads.py` prctl branch uses py2-only `Thread._Thread__bootstrap` —
  unreachable unless `python-prctl` is installed; `python_prctl` is being
  dropped in Phase 3 (3.14 names threads natively).
- `src/singleinstance.py` win32 branch `os.write(fd, str)` — Windows-only,
  revisit with the Windows work.
- Everything in the Phase 1/2 catalog (wire bytes, PoW `//`, TLS purpose swap,
  msgcoding, `buffer()`, knownnodes pickle fallback, `str(payload)` at
  `sqlite.py:98`) is unchanged and still tracked in
  [05 — Python 3 Migration](05-python3-migration.md).

## Exit criteria (all met)

1. Import sweep passes (95/95 daemon-relevant modules).
2. `pytest tests/` — 111 passed, 2 xfailed (both remaining xfails documented).
3. Foreground and daemonized boot: clean start, all threads up, clean
   shutdown, exit 0, empty error log.
