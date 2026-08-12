# Python 3 Migration

> A comprehensive Python 2 -> 3.14 incompatibility catalog with a prioritized, phased remediation roadmap.
>
> *Analyzed on Python 3.14.6 / OpenSSL 3.5.7 (Linux). Generated 2026-08-12 as part of the Python 3 modernization analysis. Every non-trivial claim is cited as `file:line`. Findings marked CONFIRMED were verified by running code on the target interpreter.*

## Python 3 Migration

**Scope**: 201 `.py` files under `./src` (excluding `src/bitmessagekivy`, `src/translations`), plus `setup.py`. Target: Python 3.14.6 / OpenSSL 3.5.7. All findings below were verified by grep and/or execution on the target interpreter unless marked SUSPECTED.

### Headline findings (CONFIRMED by execution)

- **All 195 real source files byte-compile cleanly under Python 3.14** (a `py_compile` sweep of 201 files reported only 6 failures, all of which are git-materialized symlink stubs under `src/tests/mockbm/pybitmessage/`, not code). There is **zero remaining Py2-only syntax** — no `print` statements, `except X, e`, backticks, `<>`, `exec` statements, or old octal literals. The breakage is entirely **import-time (removed stdlib)** and **runtime (bytes/str, removed attributes, division semantics)**.
- **The crypto layer already works on 3.14 + OpenSSL 3.5.7**: `python3 -m unittest discover src/pyelliptic/tests` → **34/34 tests pass**, and a manual ECDH + ECDSA sign/verify + ECIES encrypt/decrypt roundtrip succeeds.
- **Import cascade failure confirmed**: `bmconfigparser`, `helper_msgcoding`, `protocol`, `inventory`, `helper_startup`, `shared` all fail with `AttributeError: module 'configparser' has no attribute 'SafeConfigParser'`; `class_smtpServer` fails with `ModuleNotFoundError: No module named 'asyncore'`. Meanwhile `addresses`, `depends`, `state`, `paths`, `defaults`, `queues`, `helper_sql`, `network` (package init), `highlevelcrypto`, `pyelliptic`, and the vendored `network/asyncore_pollchoose` **all import cleanly** on 3.14.

---

### 1. Removed stdlib modules/APIs (3.12+)

| Item | Severity | Evidence | Status |
|---|---|---|---|
| `configparser.SafeConfigParser` | **blocker** | `src/bmconfigparser.py:18` (`SafeConfigParser = configparser.SafeConfigParser`), subclassed at `:22`, called at `:36,44,94,108,111`; also `src/bitmessageqt/settings.py:32` | CONFIRMED — root of the import cascade |
| `asyncore` | breaks-at-runtime (optional feature) | `src/class_smtpServer.py:4` | CONFIRMED removed in 3.14. Only imported when the `smtpd` config option is set (`src/bitmessagemain.py:208-211`), so not a boot blocker |
| `smtpd` | breaks-at-runtime (optional feature) | `src/class_smtpServer.py:10` — **also removed in 3.12**, not just asyncore | CONFIRMED |
| Vendored asyncore fork | OK | `src/network/asyncore_pollchoose.py`, used via `from . import asyncore_pollchoose as asyncore` in `src/network/{advanceddispatcher,networkthread,stats,connectionpool,proxy,tcp,tls}.py` | CONFIRMED imports fine on 3.14 — the network stack does **not** depend on stdlib asyncore |
| `distutils` (`StrictVersion`) | warning (env-dependent blocker) | `src/helper_startup.py:13`; used only at `:287-290` for a Windows XP/Vista version check | CONFIRMED it currently resolves via the setuptools shim (`setuptools/_distutils`) on this machine — works here, but breaks in venvs without setuptools or with setuptools ≥ 80 defaults |
| `imp`, `cgi` | — | no usages found (messagetypes uses `importlib.import_module`, `src/messagetypes/__init__.py:3`) | CONFIRMED clean |
| `ssl.wrap_socket` (removed 3.12) | warning (dead code) | `src/network/tls.py:89` — inside the `sys.version_info < (2,7,9)` else-branch, unreachable on 3.14; `ssl.PROTOCOL_SSLv23`/`PROTOCOL_TLSv1` at `:27,31` likewise unreachable | CONFIRMED dead; the live path (`ssl.PROTOCOL_TLS`, `:23`) only emits a DeprecationWarning. The exact production TLS config (`AECDH-AES256-SHA@SECLEVEL=0` + `set_ecdh_curve("secp256k1")`, `tls.py:39,74`) was **tested and accepted** by 3.14/OpenSSL 3.5.7 |
| `pkg_resources` | warning | `src/plugins/plugin.py:7,24,35-36`, `src/bitmessageqt/settings.py:60,66` | CONFIRMED still importable but emits "slated for removal" warning; migrate to `importlib.metadata` entry points |
| **Self-imposed Py3 hard exit** | **blocker** | `src/depends.py:445-449`: `if six.PY3: logger.error('PyBitmessage does not support Python 3+...'); sys.exit()` — called from `src/bitmessagemain.py:26` | CONFIRMED — even after fixing imports, the daemon deliberately refuses to start on Py3 |

**Fix pattern**: `SafeConfigParser` → `configparser.ConfigParser` (it is a straight rename since 3.2; keep `RawConfigParser` semantics in mind for `%` values — `BMConfigParser.items(self, section, True, vars)` at `src/bmconfigparser.py:94` already requests raw). `StrictVersion` → tuple comparison or `packaging.version`. Delete the `six.PY3` exit and invert the version gate.

### 2. `platform.dist()` / `linux_distribution()` (removed in 3.8)

- `setup.py:123` — `if platform.dist()[0] in ('Debian', 'Ubuntu')`, but it is wrapped in `try/except AttributeError` (`setup.py:122-129`), so it degrades gracefully (the apparmor data file is silently skipped). Severity: **warning**.
- CONFIRMED **no** occurrences in `src/` — `depends.py` and `helper_startup.py` use `sys.platform`/`platform.version()` only. (The lead's brief listed depends.py/helper_startup.py; only string tables of per-distro package names exist there, e.g. `src/depends.py:62-87`.)

### 3. Py2 syntax and idioms still present

Severity: none are syntax errors (see byte-compile result); these are per-module import or runtime failures.

| Idiom | Count | Files (samples) | Effect on 3.14 |
|---|---|---|---|
| Old-name imports | 6 sites | `src/bitmessagecurses/__init__.py:14` (`import ConfigParser`), `src/bitmessageqt/safehtmlparser.py:5,7,8` (`HTMLParser`, `urllib quote_plus`, `urlparse`), `src/bitmessageqt/addressvalidator.py:7` (`Queue`), `src/bitmessageqt/settings.py:4` (`ConfigParser`), `src/tests/core.py:9` (`Queue`) | `ModuleNotFoundError` at import of that module (UI/tests only) |
| `unicode(...)` | 48 in 9 files | `src/bitmessagecurses/__init__.py:368,...`; `src/bitmessageqt/{foldertree,support,address_dialogs,newchandialog,messageview,blacklist,safehtmlparser}.py`; `src/plugins/indicator_libmessaging.py` | `NameError` — all UI-side |
| `xrange` | 2 (excl. guarded fallback) | `src/bitmessageqt/__init__.py:2685,2936` (guarded shim in `src/fallback/umsgpack/umsgpack.py:997` is fine) | `NameError` |
| `buffer(...)` | 2 | `src/class_singleWorker.py:522-523` — `buffer(payload)`, `buffer(tag)` in `sendOnionPeerObj`, annotated `# noqa: F821`! | **`NameError` in the daemon send path** (breaks-at-runtime) |
| `.iteritems()/.itervalues()` (native, not six) | 6 | `src/bitmessageqt/retranslateui.py:9`; `src/tests/core.py:147,148,156,158,226` | `AttributeError` |
| `str.encode('base64')/.decode('hex')` codecs | ~30 | `src/bitmessagecli.py:422,444,491,517,602,...` (~28×); `src/proofofwork.py:187` (`initialHash.encode("hex")`, GPU path); `src/openclpow.py:86` (`.decode("hex")`); `src/tests/test_api.py:261` | `AttributeError`/`LookupError` — CLI client is effectively Py2-only; OpenCL PoW broken on Py3 |
| `raw_input` | 2 native | `src/bitmessagecli.py:43,1881` (aliased via six at `:23`, so actually OK — SUSPECTED fine, the alias shadows the builtin) | — |
| `dict.keys()` treated as list | 1 | `src/storage/sqlite.py:64` — `hashes = self._inventory.keys()[:]` | **`TypeError` on every iteration of sqlite inventory** (breaks-at-runtime; note default backend is `filesystem`/`sqlite` per config — verify which is active) |
| `map()` treated as list | 1 | `src/class_smtpDeliver.py:63-68` — `toLabel = map(...)` then `if toLabel:` (always truthy) and `toLabel[0]` (`TypeError`) | breaks-at-runtime in SMTP delivery feature |
| `basestring`, `sys.maxint`, `os.error`, `__cmp__`, `sort(cmp=)`, `exec`/backticks/`<>` | 0 | — | CONFIRMED clean |

### 4. bytes/str hazards (the real migration workload)

All **breaks-at-runtime**, in daemon-critical paths unless noted:

- **`src/helper_msgcoding.py:103-118` `MsgDecode.decodeExtended`**: `tmp = ""` then `tmp += got` where `got` is bytes from `zlib.decompressobj().decompress()` → `TypeError`; also `if got == "":` can never be true for `b""`. **Every received extended-encoding message crashes.** Fix: `tmp = b""`, compare `b""`, decode after unpack.
- **`src/helper_msgcoding.py:75-76` `encodeSimple`**: produces `str`, `self.length` counted in characters not bytes — wrong lengths for non-ASCII and later bytes-concat failures. Fix: encode UTF-8 first.
- **`src/class_objectProcessor.py:1060-1061`** `ackDataHasAValidHeader`: `command.rstrip('\x00')` where `command` comes from `protocol.Header.unpack` (`Struct('!L12sL4s')`, `src/protocol.py:88`) → bytes on Py3 → `TypeError`; then `command != 'object'` is a bytes-vs-str compare. Ack sending breaks.
- **`src/upnp.py:186`**: `self.sock.sendto(ssdpRequest, ...)` with a `str` → `TypeError`, swallowed by the bare `except` at `:187-188` → **UPnP silently never works**; also `src/upnp.py:98` `ssdpResponse.split('\r\n')` on bytes from `recvfrom` (`:254`) → `TypeError`.
- **`src/network/socks5.py:196` and `src/network/socks4a.py:116`**: `self.close_reason = e.message` — `.message` removed in Py3 → `AttributeError` whenever a SOCKS error occurs (Tor/proxy users). Fix: `str(e)`.
- Already Py3-aware (positive evidence the straddle was in progress): `src/network/bmproto.py:106` (`rstrip(b'\x00').decode('ascii','replace')`), `src/network/socks5.py:111,174,186` (`chr(0x01).encode()`), `src/protocol.py:239-242` (`ord()` wrapped in `except TypeError: # python3 has ints already`), `src/protocol.py:415` (`.encode('utf-8')`), `src/pyelliptic/hash.py` (separate `_equals_bytes`/`_equals_str`).
- `hashlib`/`struct`/`base64` call sites in `protocol.py`, `addresses.py`, `highlevelcrypto.py` largely already handle bytes (CONFIRMED `addresses` and `highlevelcrypto` import and pyelliptic tests pass); the residual risk is the *callers* feeding `str` (e.g. `encodeSimple` output above). A focused audit of `state.Inventory[...] = (...)` payload types and sqlite `sqlite3.Binary` sites (`src/storage/sqlite.py:36,48,83,112-117`) is needed once the daemon boots.

### 5. `six` usage — droppable

- **40 files, 74 reference lines**. Breakdown: overwhelmingly `six.moves` stdlib aliases (`queue` ×12, `configparser` ×6, `reprlib` ×3, `http_client` ×2, `urllib` ×3, `xmlrpc_*` ×3, `email_mime_text`, `range`, `input`), plus a handful of real shims: `six.add_metaclass` (`src/api.py:468`), `six.iteritems` (`src/api.py:159`, `src/bitmessageqt/settings.py:178`), `six.string_types` (`src/bmconfigparser.py:10`), `six.PY2/PY3` branches (`src/l10n.py:64,121`, `src/depends.py:445`), `six.assertRegex/assertRaisesRegex` (tests).
- Since the target is Py3-only, **six can be dropped entirely**: `six.moves.X` → stdlib name, `add_metaclass` → `metaclass=` kwarg, `iteritems` → `.items()`, `string_types` → `str`, delete `PY2` branches. Mechanical; keep it as a *cleanup* phase so diffs stay reviewable.

### 6. `__future__` / division / iterators / rounding

- Only 3 `__future__` imports remain: `src/shared.py:8` and `src/class_singleWorker.py:8` (`division`), `src/bitmessageqt/account.py:10` (`absolute_import`). **Crucially, the modules doing PoW arithmetic do *not* have `from __future__ import division`**, so `/` silently changed meaning between Py2 and Py3:
  - `src/proofofwork.py:318-323` (`getTarget`: `2 ** 64 / (...)` and `/ (2 ** 16)`), `src/protocol.py:307-310` (`isProofOfWorkSufficient`), `src/api.py:1447`. On Py2 these were integer floor divisions; on Py3 they produce **floats near/above 2^53**, where IEEE-754 rounding can shift the PoW target by up to hundreds of units versus exact integer floor. `proofofwork.run()` truncates with `int(target)` but from an already-rounded float. Severity: **warning / protocol-correctness** — objects could be accepted/rejected differently than the spec and than Py2 peers at the boundary. Fix: `//` throughout (and `int()` the TTL term).
- `map`/`filter` iterator regressions: one real hit (`class_smtpDeliver`, §3); `src/network/connectionchooser.py:24` already wraps `list(...keys())` correctly.
- `round()` banker's rounding: only cosmetic uses (`src/network/knownnodes.py:71` rating, `src/bitmessageqt/__init__.py:915,933` TTL display). Severity: negligible.
- Relative-import style: the codebase uses the dual `try: import X / except ImportError: from pybitmessage import X` pattern (e.g. `src/bmconfigparser.py:13-15`, `src/highlevelcrypto.py:14-21`) — works on Py3; no bare implicit relative imports found in scope.

### 7. Exception semantics / control flow

- `.message`: 2 sites (§4, socks5/socks4a). No other `except ... .message` uses found.
- `StopIteration` used as a control-flow exception in PoW: raised at `src/proofofwork.py:123,152,160,180,205,300` and **caught nowhere in the codebase** (CONFIRMED grep). These are plain functions, not generators, so PEP 479 does not convert them — behavior is unchanged from Py2 (worker thread dies noisily on shutdown), but it should become a dedicated exception during cleanup.
- `src/proofofwork.py:145-149` `_doFastPoW`: `except AssertionError:` around `result[i].successful()` — Py2's multiprocessing raised `AssertionError` there; Py3 returns `False`/raises `ValueError`, so a failed worker now escapes via `result[i].get()` re-raising instead. Behavior change, severity warning. Also note **Python 3.14 changed the default multiprocessing start method on Linux from `fork` to `forkserver`** — `_pool_worker` (hashlib+struct only) is safe, but children will re-import the module tree, so this only works after the import-time blockers are fixed.
- `os.error`, `sys.maxint`: none (CONFIRMED).

### 8. C extension and OpenSSL 3.x

- **`src/bitmsghash/bitmsghash.cpp` is not a CPython extension at all** — it is a plain C++ shared library exporting `extern "C" EXPORT unsigned long long BitmessagePOW(unsigned char*, unsigned long long)` (`src/bitmsghash/bitmsghash.cpp:127`), loaded via `ctypes.CDLL` (`src/proofofwork.py:362-402`). CONFIRMED: zero `PyString`/`Py_InitModule`/`PyArg_ParseTuple` symbols. **It is Python-version-independent**; only a `make -C src/bitmsghash` (needs OpenSSL headers, `-lcrypto -lpthread`) is required. It uses the low-level `SHA512_Init/Update/Final` API — *deprecated* (compile warnings) but **not removed** in OpenSSL 3.x.
- Pure-Python fallback: `_doSafePoW`/`_doFastPoW` (`src/proofofwork.py:112-163`) are logic-correct on Py3 (hashlib+struct), CONFIRMED importable logic; but expect orders-of-magnitude slowdown vs the C lib — compile the lib before real use. The OpenCL path is broken on Py3 (`initialHash.encode("hex")`, §3).
- **pyelliptic vs OpenSSL 3.5.7: WORKING (CONFIRMED)**. All bound symbols resolve (`EC_KEY_*`, `ECDH_compute_key`, `ECDSA_sign/verify`, `EVP_*`, `BN_*` — full list bound in `src/pyelliptic/openssl.py`); the legacy `ECDH_set_method`/`EC_KEY_OpenSSL` bindings are already wrapped in `except AttributeError` version branches (`src/pyelliptic/openssl.py:280-290` area). The entire low-level EC_KEY API is *deprecated* in OpenSSL 3.0 but still shipped; the 34-test pyelliptic suite plus an ECIES roundtrip passed. Residual risk: a future OpenSSL 4 removing the deprecated EC API; long-term plan should move to EVP_PKEY, but it is **not** a migration blocker.
- RIPEMD-160: `hashlib.new('ripemd160')` **works on this system** (CONFIRMED; Fedora enables it), and `src/fallback/__init__.py:18-26` falls back to pycryptodome (not installed) otherwise. On distros where ripemd160 lives in OpenSSL's legacy provider, `check_ripemd160` (`src/depends.py:194-200`) will fail without pycryptodome — document as an install prerequisite.

### GUI / peripheral (brief)

- **`src/bitmessageqt/` (25 files) is PyQt4** (`src/bitmessageqt/addressvalidator.py:9` etc.; `depends.check_pyqt` demands PyQt4 ≥ 4.8). PyQt4 is unmaintained and unavailable for Python 3.14 — the GUI needs a PyQt5/6 (or qtpy) port *in addition to* its Py2 idioms (48 `unicode()`, `HTMLParser`, `ConfigParser`, `xrange`). This is a separate project-sized effort; it does not block the daemon/API.
- `src/bitmessagecurses/__init__.py` (Py2-only imports + 21 `unicode(`/`ConfigParser` hits) and `src/bitmessagecli.py` (~28 `base64` codec calls) are Py2-only frontends.
- `src/bitmessagekivy` and `src/translations`: out of scope per brief; kivy tree already uses `print()` and appears further along, translations are Qt `.ts/.qm` assets — neither affects daemon boot.
- Tests: `src/tests/core.py:9` (`import Queue`), `:147-158,226` (`itervalues`) are Py2-only; test modules import the `pybitmessage` package via the repo-root symlink, which this checkout materialized as a 3-byte text file (environment quirk — enable `core.symlinks` or install the package).

---

### Remediation roadmap

**Phase 0 — daemon imports and boots (est. 1-2 days)**
1. `src/bmconfigparser.py:18` → `configparser.ConfigParser` (and `src/bitmessageqt/settings.py:32`); re-check `read()`/`items(raw=True)` semantics. Unblocks `protocol`, `helper_msgcoding`, `inventory`, `shared`, `network.bmproto`, `debug`, `helper_startup`.
2. `src/depends.py:445-449` — delete the `six.PY3 → sys.exit()` gate; update min-version messaging.
3. `src/helper_startup.py:13,287-290` — replace `StrictVersion` (tuple compare); don't rely on the setuptools distutils shim.
4. Build `bitmsghash.so` (`make -C src/bitmsghash`) or accept slow PoW temporarily. Smoke-boot `bitmessagemain.py -d`.

**Phase 1 — runtime correctness on the wire (est. 1-2 weeks + soak testing against real peers)**
5. `helper_msgcoding.py:103-118` bytes decompression loop; `:75` `encodeSimple` to bytes.
6. Integer division: `proofofwork.py:318-323`, `protocol.py:307-310`, `api.py:1447` → `//`.
7. `class_singleWorker.py:522-523` `buffer()` → `memoryview`/`bytes`; `class_objectProcessor.py:1060` `rstrip(b'\x00')` + bytes compare; `storage/sqlite.py:64` `list(keys())`.
8. `socks5.py:196`/`socks4a.py:116` `str(e)`; `upnp.py:98,186` bytes; `openclpow.py:86`/`proofofwork.py:187` `unhexlify`.
9. Bytes audit of inventory/sqlite payload round-trips and `class_smtpDeliver.py:63-68`.

**Phase 2 — test suite green (est. ~1 week)**
10. Fix `src/tests/core.py` (Queue, itervalues), package aliasing for `pybitmessage` imports, run `python3 -m unittest discover`; pyelliptic already passes.

**Phase 3 — frontends and optional features (est. 4-8+ weeks, parallelizable)**
11. `bitmessageqt` PyQt4→PyQt5/6 port (25 files) incl. `safehtmlparser`, `unicode()`, `xrange`; `bitmessagecurses`/`bitmessagecli` modernize or deprecate; `class_smtpServer` → `aiosmtpd` or removal.

**Phase 4 — cleanup (est. ~1 week)**
12. Drop `six` (40 files), delete `PY2` branches and dead `ssl.wrap_socket` code, `pkg_resources` → `importlib.metadata`, `PROTOCOL_TLS` → `PROTOCOL_TLS_CLIENT/SERVER`, `setup.py` `platform.dist()` removal + pyproject migration; plan an EVP_PKEY future for pyelliptic.

### Top risks / action items

- **[blocker]** `SafeConfigParser` (bmconfigparser.py:18) + the deliberate Py3 `sys.exit()` (depends.py:445-449) — nothing runs until both are fixed; together they are a same-day fix.
- **[breaks-at-runtime, silent protocol damage]** `helper_msgcoding.decodeExtended` bytes bug — every extended-encoding message received crashes decoding; must be fixed before any live-network run.
- **[protocol correctness]** Float PoW targets from `/` in proofofwork.py:318 / protocol.py:307 / api.py:1447 — off-by-rounding at 2^53 scale; switch to `//` and add a regression test comparing against exact integer math.
- **[breaks-at-runtime]** `buffer()` NameError in `class_singleWorker.py:522`, sqlite inventory `keys()[:]`, SOCKS `e.message`, UPnP str-over-socket — each disables a daemon feature (onion-peer send, sqlite backend, Tor proxying, UPnP).
- **[dependency cliff]** PyQt4 GUI cannot run on 3.14 at any price — treat the Qt port as its own workstream; daemon + API can ship Py3-only first.
- **[环境/env fragility]** `distutils` currently works only via the setuptools shim; `pkg_resources` removal is scheduled — both are cheap to eliminate now.
- **[good news]** pyelliptic/ctypes crypto and the vendored asyncore fork are already Python 3.14 + OpenSSL 3.5-clean (34/34 tests pass); `bitmsghash.cpp` needs no porting, only compiling.
